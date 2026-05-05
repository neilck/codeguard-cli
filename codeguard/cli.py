"""Command-line interface for codeguard."""

import click

from .commands.check import check
from .commands.scan import scan
from .commands.rules import rules


@click.group()
def cli():
    """CodeGuard: LLM-powered security rule checking."""
    pass


cli.add_command(check)
cli.add_command(scan)
cli.add_command(rules)


if __name__ == "__main__":
    cli()
