#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
JMComic 插件快速验证脚本
用于检查插件依赖、配置和基本功能
"""

import json
import sys
from pathlib import Path


def print_header(text):
    """打印标题"""
    print(f"\n{'='*60}")
    print(f"  {text}")
    print(f"{'='*60}\n")


def check_file_exists(filepath):
    """检查文件是否存在"""
    p = Path(filepath)
    if p.exists():
        print(f"  ✅ {filepath} - 存在")
        return True
    else:
        print(f"  ❌ {filepath} - 不存在")
        return False


def check_json_valid(filepath):
    """检查 JSON 文件是否有效"""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            json.load(f)
        print(f"  ✅ {filepath} - JSON 有效")
        return True
    except Exception as e:
        print(f"  ❌ {filepath} - JSON 错误: {e}")
        return False


def check_python_imports():
    """检查 Python 依赖"""
    modules = {
        'jmcomic': 'jmcomic>=2.6.18',
        'aiofiles': 'aiofiles>=23.0.0',
        'pyzipper': 'pyzipper>=0.3.7 (可选)',
        'astrbot': 'astrbot>=4.16',
    }
    
    results = []
    for module, version_info in modules.items():
        try:
            __import__(module)
            print(f"  ✅ {module:15} - 已安装 ({version_info})")
            results.append(True)
        except ImportError:
            print(f"  ❌ {module:15} - 未安装 (需要: {version_info})")
            results.append(False)
    
    return all(results[:-1])  # pyzipper 是可选的


def check_syntax():
    """检查 Python 语法"""
    import py_compile
    
    try:
        py_compile.compile('main.py', doraise=True)
        print(f"  ✅ main.py - 语法正确")
        return True
    except py_compile.PyCompileError as e:
        print(f"  ❌ main.py - 语法错误: {e}")
        return False


def check_config_keys():
    """检查配置键"""
    try:
        with open('_conf_schema.json', 'r', encoding='utf-8') as f:
            schema = json.load(f)
        
        expected_keys = ['download', 'send', 'compress', 'network']
        found_keys = list(schema.keys())
        
        missing = set(expected_keys) - set(found_keys)
        extra = set(found_keys) - set(expected_keys)
        
        if missing:
            print(f"  ⚠️  缺失配置组: {missing}")
        if extra:
            print(f"  ℹ️  额外配置组: {extra}")
        
        print(f"  ✅ 配置组: {found_keys}")
        return len(missing) == 0
    except Exception as e:
        print(f"  ❌ 配置检查失败: {e}")
        return False


def main():
    """主检查流程"""
    print_header("🔍 JMComic 插件验证")
    
    all_passed = True
    
    # 1. 检查文件结构
    print_header("1️⃣  文件结构检查")
    files = [
        'main.py',
        '_conf_schema.json',
        'metadata.yaml',
        'requirements.txt',
        'README.md',
    ]
    for f in files:
        if not check_file_exists(f):
            all_passed = False
    
    # 2. 检查 JSON 格式
    print_header("2️⃣  JSON 格式检查")
    if not check_json_valid('_conf_schema.json'):
        all_passed = False
    
    # 3. 检查 Python 依赖
    print_header("3️⃣  Python 依赖检查")
    if not check_python_imports():
        print("\n  ⚠️  提示：某些关键依赖未安装")
        print("  运行: pip install -r requirements.txt")
        all_passed = False
    
    # 4. 检查语法
    print_header("4️⃣  Python 语法检查")
    if not check_syntax():
        all_passed = False
    
    # 5. 检查配置
    print_header("5️⃣  配置组检查")
    if not check_config_keys():
        all_passed = False
    
    # 最终结果
    print_header("📋 最终结果")
    if all_passed:
        print("  ✅ 所有检查通过！插件可以部署")
        print("\n  后续步骤：")
        print("  1. 在 AstrBot WebUI 中加载或重载此插件")
        print("  2. 根据配置 schema 设置各项参数")
        print("  3. 在群聊中测试: /jm 350234")
        return 0
    else:
        print("  ❌ 有检查项失败，请修复后重试")
        print("\n  常见问题解决：")
        print("  - jmcomic 未安装: pip install jmcomic")
        print("  - JSON 格式错误: 检查 _conf_schema.json 编码")
        print("  - 语法错误: 检查 main.py 是否有拼写错误")
        return 1


if __name__ == '__main__':
    sys.exit(main())
