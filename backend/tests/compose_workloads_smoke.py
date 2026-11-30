import json
import time
import urllib.request
import uuid

base = "http://localhost:5000"


def call(path, data=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(
        base + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers=headers,
    )
    with urllib.request.urlopen(req, timeout=10) as response:
        return json.load(response)


token = call(
    "/auth/register",
    {
        "email": f"workload-{uuid.uuid4().hex}@example.test",
        "password": "demo-test-password",
    },
)["token"]
for config in [
    {"mode": "synthetic", "seed": 42, "currencies": 4, "orders": 20, "max_points": 10},
    {"mode": "funded", "orders": 3, "orders_per_second": 10, "amount": "100"},
]:
    run_id = call("/demo/benchmarks", config, token)["id"]
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        run = call(f"/demo/benchmarks/{run_id}", token=token)
        if run["status"] in ("FAILED", "CANCELED"):
            raise RuntimeError(run)
        if run["status"] == "COMPLETED" and (
            config["mode"] == "synthetic" or run["funded"]["fills"] >= 3
        ):
            break
        time.sleep(0.5)
    else:
        raise RuntimeError(run)
    if config["mode"] == "synthetic":
        assert len(run["result"]["results"]) == 3 and all(
            x["correct"] for x in run["result"]["results"]
        )
        print(
            "synthetic",
            run["result"]["fingerprint"],
            [
                (x["algorithm"], round(x["runtime_seconds"], 5), x["resolved_volume"])
                for x in run["result"]["results"]
            ],
        )
    else:
        print(
            "funded generated/fills:",
            run["funded"]["generated"],
            run["funded"]["fills"],
        )
