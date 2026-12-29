"""

This example demonstrates how to write a custom highlighter.

"""

from random import randint

from rich import print, reconfigure
reconfigure(irc=True)
from rich.highlighter import Highlighter
from rich.console import Console

class RainbowHighlighter(Highlighter):
    a = []
    def __init__(self, b):
        self.a = b

    def highlight(self, text):
        for i in range(len(text)):
            text.stylize(f"color({self.a[i]})", i, i + 1)
b = [ 95, 209, 143, 192, 205, 30, 148, 167, 181, 131, 203, 45, 52, 192, 221, 217, 125, 95, 231, 160, 164, 147, 34, 45, 114, 128, 16, 29, 70, 222, 136, 109, 205, 146, 181, 78, 45, 50, 102, 42, 57, 70, 118, 238, 239, 125, 137, 82, 116, 215, 252, 124, 226, 64, 119, 204, 182, 151, 254, 106, 255, 36, 203, 214, 198, 136, 233, 159, 217, 218, 224, 181, 29, 59, 231, 65, 84, 199, 135, 43, 33, 199, 104, 49, 195, 175, 188, 61, 90, 243, 240, 156, 132, 192, 102, 201, 72, 246, 130, 184, 76, 104, 52, 55, 245, 108, 173, 234, 61, 32, 75, 250, 187, 51, 75, 132, 214, 207, 212, 100, 238, 175, 51, 76, 88, 208, 85, 159, 114, 18, 83, 84, 35, 152, 143, 71, 142, 68, 141, 34, 240, 132, 17, 27, 64, 205, 184, 219, 25, 133, 163, 236, 119, 90, 142, 246, 174, 135, 109, 156, 139, 126, 69, 132, 204, 227, 82, 208, 251, 71, 30, 248, 205, 115, 202, 82, 173, 190, 163, 231, 226, 149, 222, 130, 102, 212, 133, 193, 30, 127, 233, 240, 183, 199, 219, 168, 46, 35, 233, 254 ]
#for index in range(200):
#    n = randint(16, 255)
#    b.append(n)
#print(b)
rainbow = RainbowHighlighter(b)
#print(rainbow.a)
#print(rainbow("I must not fear. Fear is the mind-killer."))
console = Console(irc=True, width=100)
irc = console.render_irc(rainbow("I must not fear. Fear is the mind-killer."), overflow="ignore", crop=False)
print(irc)
