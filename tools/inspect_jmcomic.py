import json
import inspect

res = {}
try:
    import jmcomic
    res['jmcomic_file'] = getattr(jmcomic, '__file__', None)
    res['version'] = getattr(jmcomic, '__version__', None)
    res['attrs'] = sorted([a for a in dir(jmcomic) if not a.startswith('_')])
    res['has_JmOption'] = hasattr(jmcomic, 'JmOption')
    if res['has_JmOption']:
        try:
            res['JmOption_init_sig'] = str(inspect.signature(jmcomic.JmOption.__init__))
        except Exception as e:
            res['JmOption_init_sig_error'] = str(e)
        try:
            default_opt = jmcomic.JmOption.default()
            res['JmOption_default_type'] = type(default_opt).__name__
            try:
                # try to capture a few top-level attributes from default option
                d = {}
                for k, v in getattr(default_opt, '__dict__', {}).items():
                    d[k] = type(v).__name__
                res['JmOption_default_attrs_sample'] = d
            except Exception as e:
                res['JmOption_default_attrs_error'] = str(e)
        except Exception as e:
            res['JmOption_default_error'] = str(e)
    res['has_create_option_by_file'] = hasattr(jmcomic, 'create_option_by_file')
    res['has_create_option'] = hasattr(jmcomic, 'create_option')
except Exception as e:
    res['import_error'] = str(e)

print(json.dumps(res, ensure_ascii=False, indent=2))
