from concurrent.futures import ThreadPoolExecutor


def _event(
    event_id="evt-001",
    account_id="acct-123",
    type_="CREDIT",
    amount=150.00,
    currency="USD",
    timestamp="2026-05-15T14:02:11Z",
    metadata=None,
):
    payload = {
        "eventId": event_id,
        "accountId": account_id,
        "type": type_,
        "amount": amount,
        "currency": currency,
        "eventTimestamp": timestamp,
    }
    if metadata is not None:
        payload["metadata"] = metadata
    return payload


class TestCreateAndRetrieve:
    def test_create_event_returns_201(self, client):
        resp = client.post(
            "/events",
            json=_event(metadata={"source": "mainframe-batch", "batchId": "B-9042"}),
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["eventId"] == "evt-001"
        assert body["accountId"] == "acct-123"
        assert body["type"] == "CREDIT"
        assert body["amount"] == 150.00
        assert body["metadata"] == {"source": "mainframe-batch", "batchId": "B-9042"}

    def test_get_event_by_id(self, client):
        client.post("/events", json=_event())
        resp = client.get("/events/evt-001")
        assert resp.status_code == 200
        assert resp.json()["eventId"] == "evt-001"

    def test_get_unknown_event_returns_404(self, client):
        resp = client.get("/events/does-not-exist")
        assert resp.status_code == 404


class TestIdempotency:
    def test_duplicate_event_does_not_duplicate_or_change_balance(self, client):
        first = client.post("/events", json=_event(amount=100, type_="CREDIT"))
        assert first.status_code == 201

        dup = client.post("/events", json=_event(amount=100, type_="CREDIT"))
        assert dup.status_code == 200
        assert dup.json()["eventId"] == "evt-001"

        listed = client.get("/events", params={"account": "acct-123"}).json()
        assert listed["total"] == 1
        assert len(listed["items"]) == 1

        balance = client.get("/accounts/acct-123/balance").json()
        assert balance["balance"] == 100.0

    def test_duplicate_with_different_payload_still_returns_original(self, client):
        client.post("/events", json=_event(amount=100, type_="CREDIT"))

        dup = client.post(
            "/events",
            json=_event(amount=999, type_="DEBIT"),
        )
        assert dup.status_code == 200
        body = dup.json()
        assert body["amount"] == 100
        assert body["type"] == "CREDIT"


class TestOutOfOrder:
    def test_listing_is_chronological(self, client):
        client.post(
            "/events",
            json=_event(event_id="evt-3", amount=30, timestamp="2026-05-17T10:00:00Z"),
        )
        client.post(
            "/events",
            json=_event(event_id="evt-1", amount=10, timestamp="2026-05-15T10:00:00Z"),
        )
        client.post(
            "/events",
            json=_event(event_id="evt-2", amount=20, timestamp="2026-05-16T10:00:00Z"),
        )

        resp = client.get("/events", params={"account": "acct-123"})
        assert resp.status_code == 200
        body = resp.json()
        ids = [e["eventId"] for e in body["items"]]
        assert ids == ["evt-1", "evt-2", "evt-3"]
        assert body["total"] == 3

    def test_balance_correct_regardless_of_arrival_order(self, client):
        client.post(
            "/events",
            json=_event(
                event_id="evt-late",
                amount=50,
                type_="DEBIT",
                timestamp="2026-05-10T10:00:00Z",
            ),
        )
        client.post(
            "/events",
            json=_event(
                event_id="evt-first",
                amount=200,
                type_="CREDIT",
                timestamp="2026-05-01T10:00:00Z",
            ),
        )

        balance = client.get("/accounts/acct-123/balance").json()
        assert balance["balance"] == 150.0


class TestBalanceComputation:
    def test_credits_minus_debits(self, client):
        client.post("/events", json=_event(event_id="e1", amount=500, type_="CREDIT"))
        client.post("/events", json=_event(event_id="e2", amount=200, type_="CREDIT"))
        client.post("/events", json=_event(event_id="e3", amount=300, type_="DEBIT"))
        client.post("/events", json=_event(event_id="e4", amount=50, type_="DEBIT"))

        balance = client.get("/accounts/acct-123/balance").json()
        assert balance["balance"] == 350.0
        assert balance["accountId"] == "acct-123"

    def test_balance_for_unknown_account_is_zero(self, client):
        resp = client.get("/accounts/no-such-account/balance")
        assert resp.status_code == 200
        assert resp.json()["balance"] == 0.0

    def test_balance_isolates_accounts(self, client):
        client.post(
            "/events",
            json=_event(event_id="a1", account_id="acct-A", amount=100, type_="CREDIT"),
        )
        client.post(
            "/events",
            json=_event(event_id="b1", account_id="acct-B", amount=75, type_="CREDIT"),
        )
        client.post(
            "/events",
            json=_event(event_id="b2", account_id="acct-B", amount=25, type_="DEBIT"),
        )

        assert client.get("/accounts/acct-A/balance").json()["balance"] == 100.0
        assert client.get("/accounts/acct-B/balance").json()["balance"] == 50.0


class TestValidation:
    def test_missing_required_field_rejected(self, client):
        payload = _event()
        del payload["accountId"]
        resp = client.post("/events", json=payload)
        assert resp.status_code == 422
        body = resp.json()
        assert "errors" in body
        assert any("accountId" in e["field"] for e in body["errors"])

    def test_zero_amount_rejected(self, client):
        resp = client.post("/events", json=_event(amount=0))
        assert resp.status_code == 422

    def test_negative_amount_rejected(self, client):
        resp = client.post("/events", json=_event(amount=-10))
        assert resp.status_code == 422

    def test_unknown_type_rejected(self, client):
        resp = client.post("/events", json=_event(type_="TRANSFER"))
        assert resp.status_code == 422

    def test_invalid_timestamp_rejected(self, client):
        resp = client.post("/events", json=_event(timestamp="not-a-timestamp"))
        assert resp.status_code == 422

    def test_list_events_requires_account_param(self, client):
        resp = client.get("/events")
        assert resp.status_code == 400


class TestPagination:
    @staticmethod
    def _seed(client, n, account="acct-pg"):
        for i in range(n):
            client.post(
                "/events",
                json=_event(
                    event_id=f"evt-{i:03d}",
                    account_id=account,
                    amount=10 + i,
                    timestamp=f"2026-05-{(i % 28) + 1:02d}T10:00:00Z",
                ),
            )

    def test_default_pagination_returns_first_50(self, client):
        self._seed(client, 75)
        resp = client.get("/events", params={"account": "acct-pg"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 75
        assert body["limit"] == 50
        assert body["offset"] == 0
        assert len(body["items"]) == 50

    def test_custom_limit_and_offset(self, client):
        self._seed(client, 10)
        resp = client.get(
            "/events", params={"account": "acct-pg", "limit": 3, "offset": 4}
        )
        body = resp.json()
        assert body["total"] == 10
        assert body["limit"] == 3
        assert body["offset"] == 4
        assert len(body["items"]) == 3
        ids = [e["eventId"] for e in body["items"]]
        assert ids == ["evt-004", "evt-005", "evt-006"]

    def test_offset_past_total_returns_empty(self, client):
        self._seed(client, 5)
        resp = client.get(
            "/events", params={"account": "acct-pg", "limit": 10, "offset": 100}
        )
        body = resp.json()
        assert body["total"] == 5
        assert body["items"] == []

    def test_pagination_preserves_chronological_order(self, client):
        client.post("/events", json=_event(event_id="e3", account_id="acct-pg",
            amount=30, timestamp="2026-05-17T10:00:00Z"))
        client.post("/events", json=_event(event_id="e1", account_id="acct-pg",
            amount=10, timestamp="2026-05-15T10:00:00Z"))
        client.post("/events", json=_event(event_id="e2", account_id="acct-pg",
            amount=20, timestamp="2026-05-16T10:00:00Z"))

        page1 = client.get(
            "/events", params={"account": "acct-pg", "limit": 2, "offset": 0}
        ).json()
        page2 = client.get(
            "/events", params={"account": "acct-pg", "limit": 2, "offset": 2}
        ).json()

        assert [e["eventId"] for e in page1["items"]] == ["e1", "e2"]
        assert [e["eventId"] for e in page2["items"]] == ["e3"]

    def test_invalid_pagination_rejected(self, client):
        assert client.get(
            "/events", params={"account": "acct-pg", "limit": 0}
        ).status_code == 422
        assert client.get(
            "/events", params={"account": "acct-pg", "limit": 500}
        ).status_code == 422
        assert client.get(
            "/events", params={"account": "acct-pg", "offset": -1}
        ).status_code == 422


class TestConcurrency:
    def test_simultaneous_duplicate_posts_create_exactly_one_event(self, client):
        payload = _event(
            event_id="evt-race",
            account_id="acct-race",
            amount=42,
            type_="CREDIT",
        )

        N = 20

        def post():
            return client.post("/events", json=payload)

        with ThreadPoolExecutor(max_workers=N) as pool:
            responses = list(pool.map(lambda _: post(), range(N)))

        # No request crashes the server
        assert all(r.status_code in (200, 201) for r in responses), [
            r.status_code for r in responses
        ]

        # Exactly one writer wins (201). All others see the duplicate (200).
        created = sum(1 for r in responses if r.status_code == 201)
        duplicates = sum(1 for r in responses if r.status_code == 200)
        assert created == 1, f"expected 1 creator, got {created}"
        assert duplicates == N - 1

        # All responses describe the same event.
        bodies = [r.json() for r in responses]
        assert all(b["eventId"] == "evt-race" for b in bodies)
        assert all(b["amount"] == 42 for b in bodies)

        # The DB contains exactly one row for that eventId.
        listing = client.get("/events", params={"account": "acct-race"}).json()
        assert listing["total"] == 1
        assert listing["items"][0]["eventId"] == "evt-race"

        # Balance reflects exactly one event, not N.
        balance = client.get("/accounts/acct-race/balance").json()
        assert balance["balance"] == 42

    def test_concurrent_distinct_events_all_persist(self, client):
        N = 25

        def post(i):
            return client.post(
                "/events",
                json=_event(
                    event_id=f"evt-c-{i:03d}",
                    account_id="acct-conc",
                    amount=1,
                    type_="CREDIT",
                    timestamp=f"2026-05-{(i % 28) + 1:02d}T10:00:00Z",
                ),
            )

        with ThreadPoolExecutor(max_workers=N) as pool:
            responses = list(pool.map(post, range(N)))

        # Every distinct event must persist as a 201.
        assert all(r.status_code == 201 for r in responses), [
            r.status_code for r in responses
        ]
        listing = client.get(
            "/events", params={"account": "acct-conc", "limit": 200}
        ).json()
        assert listing["total"] == N
        # Balance = N credits of 1 each.
        assert client.get("/accounts/acct-conc/balance").json()["balance"] == N
