"""Exercise scheduled matching from inside the Compose network."""

import json
import time
import urllib.request
import uuid

BASE = "http://api:5000"


def request(path, data=None, token=None, key=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if key:
        headers["Idempotency-Key"] = key
    payload = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(BASE + path, data=payload, headers=headers)
    with urllib.request.urlopen(req, timeout=10) as response:
        return json.load(response)


def main():
    suffix = uuid.uuid4().hex
    users = []
    for i, (source, destination, amount) in enumerate(
        [("AIR", "SHOP", "3"), ("SHOP", "STAY", "6"), ("STAY", "AIR", "2")]
    ):
        token = request(
            "/auth/register",
            {
                "email": f"compose-{suffix}-{i}@example.test",
                "password": "demo-test-password",
            },
        )["token"]
        if i == 0:
            if request("/batches", token=token)["queue_depth"]:
                raise RuntimeError(
                    "Smoke test requires an empty order queue; use a fresh isolated demo database"
                )
            values = request("/rates", token=token)["values"]
            expected = {"AIR": "2", "SHOP": "1", "STAY": "3"}
            if any(
                values.get(code) != {"numerator": value, "denominator": "1"}
                for code, value in expected.items()
            ):
                raise RuntimeError(
                    "Smoke test requires the default seeded reference values; use a fresh isolated demo database"
                )
        request("/demo/faucet", {"currency": source, "amount": "100"}, token)
        order = request(
            "/orders",
            {
                "source_currency": source,
                "destination_currency": destination,
                "source_amount": amount,
            },
            token,
            str(uuid.uuid4()),
        )
        users.append((token, order["id"]))
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        orders = [
            next(
                order
                for order in request("/orders", token=token)
                if order["id"] == order_id
            )
            for token, order_id in users
        ]
        if all(order["status"] == "FILLED" and order["fills"] for order in orders):
            print("Scheduled three-currency cycle settled all legs.")
            return
        time.sleep(1)
    raise RuntimeError(f"Cycle did not settle: {[order['status'] for order in orders]}")


if __name__ == "__main__":
    main()
