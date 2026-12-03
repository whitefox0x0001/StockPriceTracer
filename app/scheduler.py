import logging
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from app import config
from app.database.init_db import initialize_database
from app.services.sync import sync_all

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

def main():
    initialize_database()
    if not config.SYNC_ENABLED:
        logging.info("SYNC_ENABLED=false; scheduler will stay idle.")
    scheduler = BlockingScheduler(timezone="Asia/Taipei")
    if config.SYNC_ENABLED:
        scheduler.add_job(
            sync_all,
            CronTrigger(
                day_of_week="mon-fri",
                hour=config.SYNC_HOUR,
                minute=config.SYNC_MINUTE,
                timezone="Asia/Taipei",
            ),
            id="daily_stock_sync",
            name="Daily Taiwan stock price synchronization",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=6 * 60 * 60,
        )
        logging.info(
            "Daily sync scheduled for weekdays at %02d:%02d Asia/Taipei",
            config.SYNC_HOUR, config.SYNC_MINUTE,
        )
        logging.info("Automatic sync concurrency: %s workers", config.SYNC_WORKERS)
    scheduler.start()

if __name__ == "__main__":
    main()
