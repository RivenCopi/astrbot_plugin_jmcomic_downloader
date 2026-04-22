import ast, traceback, sys
p = r'c:/Users/98284/.astrbot/data/plugins/astrbot_plugin_jmcomic_downloader/main.py'
try:
    s = open(p, 'r', encoding='utf-8').read()
    ast.parse(s)
    print('AST ok')
except Exception:
    traceback.print_exc()
    sys.exit(1)
