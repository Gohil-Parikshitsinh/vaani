import os
import sys

os.environ["VAANI_DRY_RUN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from vaani import actions, calc, intent  # noqa: E402


def check(text, name, arg=None):
    a = intent.parse(text)
    assert a is not None and a.name == name, (text, a)
    if arg is not None:
        assert a.arg == arg, (text, a)


def math(text, expected):
    r = calc.try_calculate(text)
    assert r is not None and r[0] == expected, (text, r)


# English
check("Jarvis, open Chrome", "open_app", "chrome")
check("launch VS Code please", "open_app", "vscode")
check("open the calculator", "open_app", "calculator")
check("calculator", "open_app", "calculator")
check("open YouTube", "open_url", "https://www.youtube.com")
check("open google", "open_url", "https://www.google.com")
check("search for python tutorials", "search_web", "https://www.google.com/search?q=python+tutorials")
check("wake up", "wake_screen")
check("turn on the screen", "wake_screen")
# Hindi / Gujarati / romanized
check("क्रोम खोलो", "open_app", "chrome")
check("यूट्यूब खोलो", "open_url", "https://www.youtube.com")
check("chrome kholo", "open_app", "chrome")
check("स्क्रीन चालू करो", "wake_screen")
check("ક્રોમ ખોલો", "open_app", "chrome")
# unknown app is refused, nonsense is ignored
check("open photoshop", "unknown", "photoshop")
assert intent.parse("what a lovely day") is None
assert intent.parse("") is None
assert intent.parse("search for cats & dogs").arg.endswith("q=cats+dogs")

# YouTube
check("search youtube for lofi music", "search_web", "https://www.youtube.com/results?search_query=lofi+music")
check("play lofi on youtube", "search_web", "https://www.youtube.com/results?search_query=lofi")

# system commands
check("volume up", "volume", "up")
check("turn the volume down", "volume", "down")
check("mute", "volume", "mute")
check("lock the computer", "lock")
check("what time is it", "tell_time")

# maths
math("1 plus 1", "1 + 1 = 2")
math("1+2+5+8+9", "1 + 2 + 5 + 8 + 9 = 25")
math("calculate 1+2+5+8+9.", "1 + 2 + 5 + 8 + 9 = 25")
math("add 1 2 5 8 9", "1 + 2 + 5 + 8 + 9 = 25")
math("what is five times six", "5 * 6 = 30")
math("100 divided by 4", "100 / 4 = 25")
math("2 to the power of 10", "2 ** 10 = 1024")
math("ten minus three", "10 - 3 = 7")
math("twenty one plus three", "21 + 3 = 24")
math("one hundred five plus five", "105 + 5 = 110")
math("7 divided by 2", "7 / 2 = 3.5")
math("5 divided by 0", "5 / 0 = undefined")
math("multiply 3 4", "3 * 4 = 12")
math("1,000 plus 500", "1000 + 500 = 1500")
assert calc.try_calculate("open chrome") is None
assert calc.try_calculate("I have 5 apples") is None
assert calc.try_calculate("2 ** 9999999") is None  # exponent cap
check("1 plus 1", "calculate")
assert intent.parse("1 plus 1").speech == "1 plus 1 equals 2"

# chained commands
acts = intent.parse_all("Jarvis, open chrome and search youtube for lofi")
assert [a.name for a in acts] == ["open_app", "search_web"], acts
acts = intent.parse_all("open calculator then open youtube")
assert [a.name for a in acts] == ["open_app", "open_url"], acts
acts = intent.parse_all("search for tom and jerry")
assert len(acts) == 1 and acts[0].arg.endswith("q=tom+and+jerry"), acts
acts = intent.parse_all("add 5 and 7")
assert len(acts) == 1 and acts[0].arg == "5 + 7 = 12", acts

# "hey vaani" is stripped like "jarvis" (the planned custom wake word)
acts = intent.parse_all("Hey Vaani, open chrome and search youtube for lofi")
assert [a.name for a in acts] == ["open_app", "search_web"], acts
check("vaani open calculator", "open_app", "calculator")

# anything else unrecognized becomes a free-form question for the "ask" action
acts = intent.parse_all("blah blah")
assert len(acts) == 1 and acts[0].name == "ask" and acts[0].arg == "blah blah", acts
acts = intent.parse_all("Jarvis, who wrote the Ramayana")
assert len(acts) == 1 and acts[0].name == "ask" and acts[0].arg == "who wrote the Ramayana", acts
# Whisper noise/short acknowledgements are ignored, not asked
for noise in ["thank you", "thanks for watching", "okay", "um", ""]:
    assert intent.parse_all(noise) == [], noise
# "open <unknown app>" stays "unknown" and is never routed to the assistant
assert intent.parse_all("open photoshop") == [intent.Action("unknown", "photoshop")]

# dry-run execution never launches anything (and never calls the LLM for "ask")
assert actions.execute(intent.Action("ask", "who wrote the Ramayana")) == \
    "[dry-run] ask the assistant: who wrote the Ramayana"

for text in ["open chrome", "open youtube", "wake up", "open photoshop", "volume up",
             "what time is it", "1 plus 2"]:
    for a in intent.parse_all(text):
        print(text, "->", actions.execute(a))

print("all tests passed")
