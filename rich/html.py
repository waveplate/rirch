"""Compatibility imports for the standalone HTML-to-IRC renderer."""

from html2irc import HTML, _main, html_to_irc

__all__ = ["HTML", "html_to_irc"]

if __name__ == "__main__":
    _main()
