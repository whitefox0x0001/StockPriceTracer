from sqlalchemy import select, inspect, text
from sqlalchemy.orm import Session
from app.database.connection import engine
from app.database.models import Base, DataSource, SchemaVersion, Stock

SCHEMA_VERSION = 4

def initialize_database():
    # Idempotent table creation. For future structural changes, add Alembic migrations.
    Base.metadata.create_all(engine)
    # Add ETF classification to existing MySQL databases without deleting data.
    columns = {column["name"] for column in inspect(engine).get_columns("stocks")}
    if "asset_type" not in columns:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE stocks ADD COLUMN asset_type VARCHAR(20) NOT NULL DEFAULT 'STOCK'"))
    # 庫存交易：新增「整筆總成本」與「整張／零股」欄位（既有資料保留，NULL 代表舊算法）。
    tx_columns = {column["name"] for column in inspect(engine).get_columns("portfolio_transactions")}
    with engine.begin() as connection:
        if "total_cost" not in tx_columns:
            connection.execute(text("ALTER TABLE portfolio_transactions ADD COLUMN total_cost DECIMAL(18,4) NULL"))
        if "trade_unit" not in tx_columns:
            connection.execute(text("ALTER TABLE portfolio_transactions ADD COLUMN trade_unit VARCHAR(10) NOT NULL DEFAULT 'ODD'"))
    with Session(engine) as session:
        if not session.get(SchemaVersion, SCHEMA_VERSION):
            session.add(SchemaVersion(version=SCHEMA_VERSION, description="Portfolio ledger: lot/odd-lot units, total buy cost, FIFO and moving-average cost"))
        for name in ("TWSE", "TPEX", "TWSE_ETF", "TPEX_ETF", "yfinance"):
            exists = session.scalar(select(DataSource).where(DataSource.source_name == name))
            if not exists:
                session.add(DataSource(source_name=name, enabled=True))
        # Remove only legacy demo seed rows (the original initializer stored them with NULL names).
        session.query(Stock).filter(
            Stock.symbol.in_(["2330", "2317", "2454"]),
            Stock.name.is_(None),
            ~Stock.prices.any(),
        ).delete(synchronize_session=False)
        # Do not insert demo/default stocks; users add instruments by searching.
        session.commit()
    print(f"Database initialized; schema version={SCHEMA_VERSION}")

if __name__ == "__main__":
    initialize_database()
