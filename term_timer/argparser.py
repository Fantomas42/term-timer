"""Custom ArgumentParser with enhanced help message formatting."""
# ruff: file-ignore[any-type]
import argparse
from typing import Any


class ArgumentParser(argparse.ArgumentParser):
    """
    Custom ArgumentParser with enhanced help formatting.

    Capitalizes section titles and help text for better presentation.
    """

    class _ArgumentGroup(argparse._ArgumentGroup):  # ruff: ignore[private-member-access]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self.title = self.title and self.title.title()

    class _HelpFormatter(argparse.RawTextHelpFormatter):
        def _format_usage(self, *args: Any, **kwargs: Any) -> str:
            return super()._format_usage(*args, **kwargs).replace(
                'usage:', 'Usage:', 1,
            )

        def _format_action_invocation(self, action: argparse.Action) -> str:
            action.help = action.help and (
                action.help[0].upper() + action.help[1:]
            )
            if action.help and not action.help.endswith('.'):
                action.help = f'{ action.help }.'
            return super()._format_action_invocation(action)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Initialize ArgumentParser with custom help formatter."""
        kwargs['formatter_class'] = self._HelpFormatter
        super().__init__(*args, **kwargs)

    def add_argument_group(self, *args: Any, **kwargs: Any) -> _ArgumentGroup:
        """
        Add argument group with custom formatting.

        Returns:
            Custom _ArgumentGroup instance with title capitalization.

        """
        group = self._ArgumentGroup(self, *args, **kwargs)
        self._action_groups.append(group)
        return group
