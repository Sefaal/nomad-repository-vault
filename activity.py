"""Local branch activity, independent of upstream polling and AI."""
import subprocess
import time

from vault import git

DAY = 86400
LIMIT = 5000


def branch_days(path):
    """Store only unique UTC commit dates. Ignore private archive and PR namespaces."""
    today = int(time.time()) // DAY
    start = today - 89
    try:
        if not git(path, 'for-each-ref', '--count=1', '--format=%(objectname)', 'refs/current/heads/'):
            return 'unknown'
        lines = git(path, 'log', '--format=%ct', f'--max-count={LIMIT + 1}',
                    f'--since=@{start * DAY}', '--glob=refs/current/heads/*', '--').splitlines()
        days = {int(t)//DAY for t in lines[:LIMIT] if start <= int(t)//DAY <= today}
        if len(lines)>LIMIT and len(days)<85:
            return 'unknown'  # Truncated history could underestimate activity.
        if lines and not days:
            return 'unknown'
        return ','.join(map(str,sorted(days)))
    except (OSError,ValueError,subprocess.SubprocessError):
        return 'unknown'


def suggestion(row):
    """Return (interval, active days) or None. Zero means manual only."""
    activity = row['activity']
    if not row['last'] or activity in (None,'unknown'):
        return None
    today = int(time.time()) // DAY
    if not row['checked'] or today - int(row['checked'])//DAY >= 90:
        return None
    count = sum(today-89 <= int(d) <= today for d in activity.split(',') if d)
    for threshold, hours in ((85,12),(30,24),(8,72),(1,168),(0,0)):
        if count >= threshold:
            return hours,count
