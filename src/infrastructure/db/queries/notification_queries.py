"""
@module: notification queries
"""

NOTIFICATION_COLUMNS = """
    SELECT
        id,
        user_id,
        type,
        title,
        body,
        link,
        read_at,
        created_at
    FROM notification
"""

CREATE_NOTIFICATION = """
    INSERT INTO notification (
        user_id,
        type,
        title,
        body,
        link
    )
    VALUES (
        %(user_id)s,
        %(type)s,
        %(title)s,
        %(body)s,
        %(link)s
    )
    RETURNING id
"""

GET_NOTIFICATION_BY_ID = NOTIFICATION_COLUMNS + """
    WHERE id = %(id)s
"""

# Latest first, which is the order idx_notification_user already carries.
LIST_NOTIFICATIONS_BY_USER = NOTIFICATION_COLUMNS + """
    WHERE user_id = %(user_id)s
    ORDER BY created_at DESC, id DESC
    LIMIT %(limit)s
    OFFSET %(offset)s
"""

COUNT_UNREAD_NOTIFICATIONS = """
    SELECT COUNT(*) AS total
    FROM notification
    WHERE user_id = %(user_id)s
      AND read_at IS NULL
"""

MARK_NOTIFICATIONS_AS_READ = """
    UPDATE notification
    SET read_at = %(read_at)s
    WHERE user_id = %(user_id)s
      AND read_at IS NULL
"""
