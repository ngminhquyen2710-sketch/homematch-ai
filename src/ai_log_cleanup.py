"""Bounded log expiry using a separate restricted database identity."""

import json
import logging
import os
import threading

import psycopg

log = logging.getLogger(__name__)


def run(database_url):
    with psycopg.connect(database_url, connect_timeout=10) as connection:
        connection.execute("SET statement_timeout = '60s'")
        result = connection.execute('SELECT ai_logs_maintenance()').fetchone()[0]
    return result


def start_background():
    database_url = os.environ.get('HM_AI_LOG_CLEANUP_DATABASE_URL')
    if not database_url:
        return None
    stop = threading.Event()

    def loop():
        while not stop.is_set():
            try:
                result = run(database_url)
                log.info('ai_log_cleanup_completed %s', json.dumps(result))
            except Exception:
                # Connection exception text may contain the credential-bearing DSN.
                log.error('ai_log_cleanup_failed')
            stop.wait(3600)

    thread = threading.Thread(target=loop, name='ai-log-cleanup', daemon=True)
    thread.start()
    return stop


def main():
    print(json.dumps({'ai_log_cleanup': run(os.environ['HM_DATABASE_URL'])}))


if __name__ == '__main__':
    main()
