"""Dedicated durable worker. Run with python -m src.worker [--once]."""
import argparse
import logging
import threading
import time

from src.core.tenant_context import tenant_scope
from src.services import job_service as jobs
from src.services.property_index import call_index_worker

log = logging.getLogger(__name__)


def execute(lease):
    payload = jobs.decrypt(lease.row['encrypted_payload'])
    if lease.row['kind'] == 'IMPORT':
        from src.services import import_service
        with jobs.worker_db() as c:
            return import_service.execute(c, payload['batch_id'], payload['reviewed_version'])
    if lease.row['kind'] == 'INDEX':
        return call_index_worker('index_property', {'property_id': payload['property_id']})
    operation = payload.get('operation')
    if operation == 'assistant':
        return call_index_worker(operation, payload['body'])
    if operation == 'commercial_analysis':
        from src.services import usage_service
        with jobs.worker_db() as c:
            row = usage_service.for_job(c, lease.job_id)
        if not row:
            raise ValueError('Missing usage operation')
        return call_index_worker(operation, {**payload['body'], 'input_revision': row['input_revision'], 'model_version': row['model_version']})
    if operation != 'find' or not isinstance(payload.get('body'), dict):
        raise ValueError('Unsupported analysis adapter')
    from src.api.routes.sale_ai import redact_output
    return redact_output(call_index_worker(operation, payload['body']))


def run_once(handler=None, *, lease_seconds=120):
    lease = jobs.claim(lease_seconds=lease_seconds)
    if lease is None:
        return None
    if not jobs.ready(lease):
        return lease.job_id
    stop = threading.Event()
    lost = threading.Event()

    def heartbeat():
        while not stop.wait(max(0.25, lease_seconds / 3)):
            try:
                jobs.renew(lease, lease_seconds=lease_seconds)
            except Exception:
                lost.set()
                return

    thread = threading.Thread(target=heartbeat, name='job-lease-heartbeat', daemon=True)
    thread.start()
    try:
        if handler is None and lease.row['kind'] == 'ANALYSIS':
            jobs.mark_external_dispatch(lease)
        with tenant_scope(jobs.actor_context(lease)):
            from ai_ops import runtime
            with runtime.span('job.' + lease.row['kind'].lower(), {'job_id': str(lease.job_id)}, service='worker'):
                result = (handler or execute)(lease)
        if not lost.is_set():
            jobs.finish(lease, result=result)
    except Exception:
        if not lost.is_set():
            # Analysis adapters mark dispatch before network I/O. A timeout or
            # lost response cannot establish whether the remote work completed.
            with tenant_scope(lease.metadata_context()), jobs.worker_db() as c:
                row = c.execute('SELECT external_dispatch_started FROM jobs WHERE id=%s', (lease.job_id,)).fetchone()
            ambiguous = lease.row['kind'] == 'ANALYSIS' and row and row['external_dispatch_started']
            jobs.finish(lease, state='UNKNOWN' if ambiguous else 'FAILED',
                        error_code='DISPATCH_OUTCOME_UNKNOWN' if ambiguous else 'EXECUTION_FAILED',
                        retry=not ambiguous)
    finally:
        stop.set()
        thread.join(timeout=5)
    return lease.job_id


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--maintenance-once',action='store_true')
    parser.add_argument('--jobs-only',action='store_true',help='Process durable jobs without mail or lifecycle maintenance')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    from ai_ops import runtime
    runtime.configure(db_factory=jobs.worker_db, service='worker')
    from src.core import config
    from src.services import notification_service as notifications
    if args.maintenance_once:
        notifications.maintain()
        notifications.deliver_one()
        return
    if not args.once:
        from src.ai_log_cleanup import start_background
        start_background()
    idle = threading.Event()
    next_maintenance=0
    while True:
        if config.settings.tenant_enforcement and not args.once and not args.jobs_only and time.monotonic()>=next_maintenance:
            next_maintenance=time.monotonic()+60
            try:
                notifications.maintain()
            except Exception:
                log.error('lifecycle_maintenance_failed')
        if config.settings.tenant_enforcement and not args.once and not args.jobs_only:
            try:
                notifications.deliver_one()
            except Exception:
                log.error('notification_delivery_cycle_failed')
        try:
            completed = run_once()
        except Exception:
            log.error('durable_worker_cycle_failed')
            if args.once:
                raise
            completed = None
        if args.once:
            return
        if completed is None:
            idle.wait(2)


if __name__ == '__main__':
    main()
