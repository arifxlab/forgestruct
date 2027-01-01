"""One API process for the rate-limit test. It reads commands from stdin, one JSON line each."""

import asyncio
import json
import sys

from backend.app.core.rate_limit import ApiRateLimiter, RequestClass, RequestIdentity
from redis.asyncio import Redis, from_url


async def main(redis_url: str, options: dict[str, float]) -> None:
    redis: Redis = from_url(
        redis_url, decode_responses=True, socket_connect_timeout=0.5, socket_timeout=0.5
    )
    limiter = ApiRateLimiter(
        redis,
        dict.fromkeys(RequestClass, 20),
        process_count=2,
        window_seconds=options["window_seconds"],
        lease_seconds=options["lease_seconds"],
        redis_retry_seconds=options["redis_retry_seconds"],
    )
    lease = asyncio.create_task(limiter.keep_lease())
    print("ready", flush=True)
    while line := await asyncio.to_thread(sys.stdin.readline):
        command = json.loads(line)
        identity = RequestIdentity(command["key"])
        results = await asyncio.gather(
            *(
                limiter.retry_after(identity, RequestClass(command["class"]))
                for _ in range(command["requests"])
            )
        )
        print(results.count(None), flush=True)
    lease.cancel()
    await redis.aclose()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], json.loads(sys.argv[2])))
