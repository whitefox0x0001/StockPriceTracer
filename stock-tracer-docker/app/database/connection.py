from sqlalchemy import create_engine
from sqlalchemy.engine import URL
from app import config

def build_engine():
    if not config.DB_PASSWORD:
        raise RuntimeError("DB_PASSWORD is not configured. Check your .env file.")
    url = URL.create(
        "mysql+pymysql",
        username=config.DB_USER,
        password=config.DB_PASSWORD,
        host=config.DB_HOST,
        port=config.DB_PORT,
        database=config.DB_NAME,
        query={"charset": "utf8mb4"},
    )
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_recycle=1800,
        pool_size=5,
        max_overflow=10,
        connect_args={"connect_timeout": 8},
    )

engine = build_engine()
