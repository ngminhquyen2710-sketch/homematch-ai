from config import get_settings
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from src.core.tenant_context import current_tenant, install_sqlalchemy_context


class Base(DeclarativeBase):
    pass


_settings = get_settings()
_connect_args = {"check_same_thread": False} if _settings.database_url.startswith("sqlite") else {}
engine = create_engine(_settings.database_url, connect_args=_connect_args)
install_sqlalchemy_context(engine)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_session() -> Session:
    session=SessionLocal()
    @event.listens_for(session,'after_begin')
    def scope_private_ai(session, transaction, connection):
        if connection.dialect.name=='postgresql' and current_tenant() is not None:
            connection.execute(text("SELECT set_config('app.ai_scope','private-worker',true)"))
    return session
