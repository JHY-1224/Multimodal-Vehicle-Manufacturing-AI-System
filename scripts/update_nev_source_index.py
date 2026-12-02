"""Refresh the tracked Markdown index of the current NEV source and API."""

import ast
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / 'docs/NEV_SOURCE_INDEX.md'
PYTHON_GROUPS = {
    '工艺助手与知识库': ('assistant_app/backend', 'assistant_app/scripts'),
    '品质与业务协同': ('quality',),
    '数据、训练与集成': ('day1', 'day2', 'scripts'),
    '数据库迁移': ('migrations',),
}
DEFINITION_TYPES = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
HTTP_METHODS = {'get', 'post', 'put', 'patch', 'delete', 'options', 'head', 'websocket'}
TS_SYMBOL = re.compile(r'^(?:export\s+)?(?:default\s+)?(?:async\s+)?'
                       r'(?:class|function|const|type|interface|enum)\s+([a-zA-Z_$][\w$]*)')


def source_link(path, line=None, label=None):
    relative = path.relative_to(ROOT).as_posix()
    return f'[{label or relative}](../{relative}' + (f'#L{line}' if line else '') + ')'


def python_definitions(tree):
    for node in tree.body:
        if isinstance(node, DEFINITION_TYPES):
            yield node.lineno, node.name
        if isinstance(node, ast.ClassDef):
            for statement in node.body:
                if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    yield statement.lineno, node.name + '.' + statement.name


def python_routes(tree):
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            if (isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute)
                    and decorator.func.attr in HTTP_METHODS and decorator.args
                    and isinstance(decorator.args[0], ast.Constant)
                    and isinstance(decorator.args[0].value, str)):
                yield node.lineno, decorator.func.attr.upper(), decorator.args[0].value, node.name


def main():
    lines = ['# 整车项目源码与接口索引', '',
             '由当前源码生成。Python 按模块公开定义与类成员列出，HTTP 路径按静态装饰器列出。'
             '动态注册、前缀、业务状态与授权契约见所列实现和[项目手册](NEV_PROJECT_MANUAL.md)。', '']
    routes = []
    python_count = 0
    for group, folders in PYTHON_GROUPS.items():
        lines += [f'## {group}', '']
        for folder in folders:
            for path in sorted((ROOT / folder).rglob('*.py')):
                relative = path.relative_to(ROOT)
                if any(part in {'outputs', 'dataset', '__pycache__', 'tests'} or part.startswith('.')
                       for part in relative.parts) or path.is_symlink():
                    continue
                tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(relative))
                items = list(python_definitions(tree))
                routes.extend((path, *item) for item in python_routes(tree))
                if not items:
                    continue
                python_count += 1
                links = ', '.join(source_link(path, number, f'`{name}`') for number, name in items)
                lines += [f'- {source_link(path)} · {links}']
        lines.append('')
    lines += ['## 静态 HTTP 与 WebSocket 路径', '']
    for path, number, verb, route, name in sorted(routes, key=lambda item: (item[0], item[1])):
        lines.append(f'- `{verb} {route}` · {source_link(path, number, name)}')
    lines += ['', '## 两套网页源码', '']
    for folder in ('assistant_app/frontend/src', 'frontend/src'):
        for path in sorted((ROOT / folder).rglob('*')):
            if path.suffix not in {'.ts', '.tsx', '.css'} or not path.is_file():
                continue
            entries = [source_link(path, n, f'`{match[1]}`')
                       for n, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1)
                       if (match := TS_SYMBOL.match(line))]
            lines.append(f'- {source_link(path)}' + (' · ' + ', '.join(entries) if entries else ''))
    lines += ['', '## 交换合同及回归入口', '',
              '每个 JSON Schema 对应一个版本化的数据、权限或事件合同。'
              '各模块的测试范围见源码引用和[验收手册](VALIDATION_AND_DELIVERY.md)。', '']
    for folder, pattern in (('schemas', '*.json'), ('assistant_app/tests', 'test_*.py'),
                            ('tests', 'test_*.py'), ('day1/tests', 'test_*.py'), ('day2/tests', 'test_*.py')):
        items = sorted((ROOT / folder).glob(pattern))
        lines.append(f'- `{folder}` · ' + ', '.join(source_link(path, label=path.name) for path in items))
    lines.append('')
    TARGET.write_text('\n'.join(lines), encoding='utf-8')
    print(f'{python_count} Python modules and {len(routes)} static routes indexed in {TARGET.relative_to(ROOT)}')


if __name__ == '__main__':
    main()
