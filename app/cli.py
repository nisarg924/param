"""Operator commands. Run `python -m app.cli --help`."""

import argparse
import asyncio
from pathlib import Path

from pydantic import TypeAdapter

from app.config import get_settings
from app.database import engine, session_factory
from app.schemas.job import JobIn
from app.services import alert_service, job_service

SAMPLE_FILE = Path(__file__).parent.parent / "data" / "sample_jobs.json"


async def import_jobs(path: Path, source: str) -> None:
    jobs = TypeAdapter(list[JobIn]).validate_json(await asyncio.to_thread(path.read_bytes))
    if get_settings().is_production and any(job.is_sample for job in jobs):
        raise SystemExit("Refusing to import sample jobs in production.")
    async with session_factory() as session:
        count = await job_service.upsert_jobs(session, source, jobs)
    print(f"Imported {count} jobs from {path}")


async def _main(args: argparse.Namespace) -> None:
    try:
        match args.command:
            case "seed":
                await import_jobs(SAMPLE_FILE, "sample")
            case "import-jobs":
                await import_jobs(args.file, args.source)
            case "send-alerts":
                print(f"Sent {await alert_service.send_alerts(args.frequency)} alert(s)")
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("seed", help="load clearly labelled sample jobs (development only)")
    importer = commands.add_parser("import-jobs", help="load a curated JSON file of real jobs")
    importer.add_argument("file", type=Path)
    importer.add_argument("--source", default="curated")
    alerts = commands.add_parser("send-alerts", help="send alerts now")
    alerts.add_argument("frequency", choices=["daily", "weekly"])
    asyncio.run(_main(parser.parse_args()))


if __name__ == "__main__":
    main()
