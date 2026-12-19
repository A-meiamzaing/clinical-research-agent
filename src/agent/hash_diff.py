"""Report version changes without weakening review invalidation."""
import json

def changed_keys(saved, current):
    saved=saved if isinstance(saved,dict) else {}
    current=current if isinstance(current,dict) else {}
    return {'added':sorted(set(current)-set(saved)), 'removed':sorted(set(saved)-set(current)),
            'modified':sorted(k for k in set(saved)&set(current) if saved[k]!=current[k])}

def mismatch(message, saved, current):
    error=ValueError(message+' changed_keys='+json.dumps(changed_keys(saved,current),ensure_ascii=False,sort_keys=True))
    error.changed_keys=changed_keys(saved,current)
    return error
