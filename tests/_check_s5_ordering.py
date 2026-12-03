"""Quick check: LLM ordering of set_tbl_font vs set_tbl_header_font for Scenario 5"""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))
from llm_client import get_client
from agent_loop import SYSTEM_PROMPT, TOOLS, inspect_document

client = get_client()
msgs = [
    {'role': 'system', 'content': SYSTEM_PROMPT},
    {'role': 'system', 'content': '[已上传: 毕业设计.docx] 文档已就绪。'},
    {'role': 'user', 'content': '[已上传: 毕业设计.docx]\n\n表头用黑体加粗五号，表体用宋体小五，所有表都设三线表'}
]

for i in range(3):
    msg = client.chat(msgs, tools=TOOLS, tool_choice='auto', temperature=0.0)
    tcs = msg.get('tool_calls') or []
    if not tcs:
        print(f'FINAL REPLY: {msg.get("content","")[:300]}')
        break
    
    msgs.append({'role': 'assistant', 'content': msg.get('content',''), 'tool_calls': tcs})
    for tc in tcs:
        fn = tc['function']['name']
        args = json.loads(tc['function']['arguments'] or '{}')
        if fn == 'apply_operations':
            ops = args.get('operations', [])
            print(f'apply_operations ({len(ops)} ops):')
            for j, op in enumerate(ops):
                action = op.get('action')
                params = op.get('params', {})
                ti = params.get('tbl_index', '?')
                fea = params.get('font_eastAsia', '')
                bold = params.get('bold', '')
                print(f'  [{j}] {action} tbl_index={ti} fea={fea} bold={bold}')
        else:
            print(f'{fn}(...)')
        
        # Simulate tool
        if fn == 'inspect_document':
            res = inspect_document(Path(__file__).resolve().parent.parent / "output" / "毕业设计.docx")
        else:
            res = {'ok': True, 'logs': ['[OK] simulated'], 'changed': 1}
        msgs.append({'role': 'tool', 'tool_call_id': tc['id'], 'content': json.dumps(res, ensure_ascii=False)})
