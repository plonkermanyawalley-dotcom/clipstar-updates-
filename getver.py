import re
print(re.search(r'^APP_VERSION = "([\d.]+)"', open("clipstar.py", encoding="utf-8").read(), re.M).group(1))
