"""Background admission window, fixed to Moscow time (UTC+03:00)."""
from datetime import datetime,timedelta,timezone

MSK=timezone(timedelta(hours=3),'MSK')


def window_hours(config):
    settings=config.get('schedule_window',{})
    start=settings.get('start_hour',3);end=settings.get('end_hour',7)
    if type(start) is not int or type(end) is not int or not 0<=start<end<=23:
        raise ValueError('schedule_window: нужны целые часы 0 <= start_hour < end_hour <= 23')
    return start,end


def admission(config,now=None):
    start,end=window_hours(config)
    current=(now or datetime.now(MSK)).astimezone(MSK)
    allowed=start<=current.hour<end
    end_time=current.replace(hour=end,minute=0,second=0,microsecond=0)
    return dict(allowed=allowed,window=f'{start:02d}:00–{end:02d}:00 МСК',
                remaining_seconds=max(0,int((end_time-current).total_seconds())) if allowed else 0)


def next_boundary(config,now=None):
    start,end=window_hours(config)
    current=(now or datetime.now(MSK)).astimezone(MSK)
    boundary=current.replace(hour=start,minute=0,second=0,microsecond=0)
    if current.hour>=end:boundary+=timedelta(days=1)
    return boundary.isoformat(timespec='seconds')
