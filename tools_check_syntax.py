import ast, traceback
p = 'c:/Users/98284/.astrbot/data/plugins/astrbot_plugin_jmcomic_downloader/main.py'
try:
    src = open(p, 'r', encoding='utf-8').read()
    ast.parse(src)
    print('AST ok')
except Exception:
    traceback.print_exc()
