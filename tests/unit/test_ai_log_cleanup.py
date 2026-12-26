from src import ai_log_cleanup


def test_cleanup_uses_only_expiry_function_with_bounded_connection(monkeypatch):
    calls = []

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, sql):
            calls.append(sql)
            return self

        def fetchone(self):
            return ({'traces_deleted': 3},)

    def connect(url, **kwargs):
        assert url == 'restricted-cleanup-identity'
        assert kwargs == {'connect_timeout': 10}
        return Connection()

    monkeypatch.setattr(ai_log_cleanup.psycopg, 'connect', connect)
    assert ai_log_cleanup.run('restricted-cleanup-identity') == {'traces_deleted': 3}
    assert calls == ["SET statement_timeout = '60s'", 'SELECT ai_logs_maintenance()']


def test_cleanup_is_disabled_without_separate_credential(monkeypatch):
    monkeypatch.delenv('HM_AI_LOG_CLEANUP_DATABASE_URL', raising=False)
    assert ai_log_cleanup.start_background() is None
