from rich import print, reconfigure
reconfigure(irc=True)

print("If your terminal supports links, the following text should be clickable:")
print("[link=https://example.org][i]Visit [red]my[/red][/i] [yellow]Blog[/]")
