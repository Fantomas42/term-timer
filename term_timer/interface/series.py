"""Names of the averages and of the records of a session."""
# Emoji celebrating a freshly broken record, per series entry, with a
# generic fallback for any size/kind not listed
SERIES_RECORD_EMOJI: dict[tuple[str, int], str] = {
    ('ao', 5): '💥',
    ('ao', 12): '💪',
    ('ao', 100): '👑',
    ('ao', 1000): '🏆',
}
SERIES_RECORD_EMOJI_FALLBACK = '✨'


def series_label(token: str) -> str:
    """
    Name an average.

    Args:
        token: Its token, such as ``ao5``.

    Returns:
        ``Ao5``.

    """
    return token.capitalize()


def record_name(kind: str) -> tuple[str, str]:
    """
    Name a record.

    Args:
        kind: ``single``, or the token of an average.

    Returns:
        Its emoji and its name.

    """
    if kind == 'single':
        return '🚀', 'New PB!'

    return (
        SERIES_RECORD_EMOJI.get(
            (kind[:2], int(kind[2:])), SERIES_RECORD_EMOJI_FALLBACK,
        ),
        f'Best { series_label(kind) }',
    )
