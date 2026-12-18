import sys
import init
import asyncio


if __name__ == '__main__':
    if len(sys.argv) < 2:
        raise ValueError("cron not found")

    init.main()

    cron = sys.argv[1]
    if cron == "statistics":
        from crons import statistics
        asyncio.run(statistics.main())
    elif cron == "clear":
        from crons import clear
        asyncio.run(clear.main())
    elif cron == "reload":
        from crons import reload
        asyncio.run(reload.main())
    elif cron == "global-rating":
        from crons import global_rating
        printing = len(sys.argv) > 2 and sys.argv[2] == '--printing'
        asyncio.run(global_rating.main(printing))
    else:
        raise ValueError("cron not found")
