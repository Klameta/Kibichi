from __future__ import annotations

import argparse
import logging
import os
import sys
import time as time_module
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

import sqlalchemy as sa

from .chain import AuditChainError, verify_audit_chain
from .pack import AuditPackError, verify_audit_pack

logger = logging.getLogger("audit")
HEARTBEAT_FILE = Path(
    os.environ.get("AUDIT_VERIFIER_HEARTBEAT_FILE", "/tmp/audit-verifier.last-success")
)


def _next_midnight_delay() -> float:
    now = datetime.now(timezone.utc)
    tomorrow = now.date() + timedelta(days=1)
    midnight = datetime.combine(tomorrow, time.min, tzinfo=timezone.utc)
    return max(1.0, (midnight - now).total_seconds())


def _verify_database_chain() -> bool:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        logger.error("DATABASE_URL is required for audit chain verification.")
        return False
    engine = sa.create_engine(database_url, pool_pre_ping=True)
    try:
        result = verify_audit_chain(engine)
        logger.info(
            "Audit chain verified: %s entries, head %s.",
            result["entries"],
            result["head_hash"],
        )
        HEARTBEAT_FILE.write_text(
            datetime.now(timezone.utc).isoformat(),
            encoding="utf-8",
        )
        return True
    except AuditChainError:
        logger.exception("Audit chain verification failed.")
        return False
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m audit")
    subparsers = parser.add_subparsers(dest="command", required=True)
    verify_parser = subparsers.add_parser(
        "verify", help="verify a signed audit pack offline"
    )
    verify_parser.add_argument("pack", help="Path to the audit pack ZIP.")
    chain_parser = subparsers.add_parser(
        "verify-chain",
        help="verify the database audit hash chain",
    )
    chain_parser.add_argument(
        "--schedule",
        action="store_true",
        help="verify on startup and then nightly at 00:00 UTC",
    )
    arguments = parser.parse_args(argv)
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    if arguments.command == "verify":
        try:
            manifest = verify_audit_pack(arguments.pack)
        except (AuditPackError, OSError) as error:
            print(f"Audit pack verification failed: {error}", file=sys.stderr)
            return 1
        signers = manifest.get("signer_public_keys_sha256")
        signer_summary = (
            ", ".join(sorted(signers))
            if isinstance(signers, dict)
            else manifest.get("signer_public_key_sha256", "legacy")
        )
        print(
            "Audit pack verified: "
            f"signal {manifest['signal_id']}, signer(s) {signer_summary}."
        )
        return 0

    if not arguments.schedule:
        return 0 if _verify_database_chain() else 1
    while True:
        _verify_database_chain()
        time_module.sleep(_next_midnight_delay())


if __name__ == "__main__":
    raise SystemExit(main())
