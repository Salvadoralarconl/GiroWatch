"""Local data service for the Sonda-style GiroWatch interface."""
from copy import deepcopy
import json
from pathlib import Path
import threading

from error_review import validate_rules
from folder_profiles import validate_folder_profile, discover_logs, latest_log


def read_json(path, default):
    return json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else deepcopy(default)


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8')
    temporary.replace(path)


def find_profile(profiles, application):
    return next((value for key, value in profiles.items() if key.casefold() == application.casefold()), None)


class WatchStore:
    def __init__(self, root):
        self.root = Path(root)
        self.path = self.root / 'web_data' / 'state.json'
        self.lock = threading.RLock()
        from monitoring_service import Monitor
        self.monitor = Monitor(self)
        from home_errors import HomeErrors
        self.home_errors = HomeErrors(self)
        # Server and background-program logs: separate profiles, cursors and findings.
        from service_monitoring import ServiceMonitor
        self.services = ServiceMonitor(self.root, **self.service_options())
        # Reference logs: opened on request only, never scanned.
        from log_library import LogLibrary
        self.log_library = LogLibrary(self.root, allowed_roots=self.service_options().get('allowed_roots'))

    def service_options(self):
        return {}

    def profiles(self):
        """Saved error rules per payer app."""
        errors = read_json(self.root / 'error_profiles.json', {})
        deleted = read_json(self.root / 'web_data' / 'deleted_profiles.json', {})
        return {name: value for name, value in errors.items() if f'errors:{name.casefold()}' not in deleted}

    def application_log(self, application):
        folder = self.profile('folders', application)['profile']
        if not folder:
            raise ValueError('Configure a log folder for this application first.')
        relative = latest_log(folder)
        path = Path(folder['path']) / relative
        with path.open('rb') as stream:
            content = stream.read()
        return {'application': application, 'filename': relative,
                'text': content.decode('utf-8-sig', errors='replace'), 'truncated': False}

    def contacts(self, payload=None):
        path=self.root / 'web_data' / 'contacts.json'
        with self.lock:
            data=read_json(path,{})
            if payload is not None:
                application=payload.get('application','').strip()
                entries=payload.get('contacts')
                if not application or len(application)>120:
                    raise ValueError('Enter an application name (up to 120 characters).')
                fields=('country','code','main','payer','distribution','phone','email','notes')
                if not isinstance(entries,list) or len(entries)>200:
                    raise ValueError('Use up to 200 contacts per application.')
                for entry in entries:
                    if not isinstance(entry,dict) or any(not isinstance(entry.get(field,''),str) or len(entry.get(field,''))>10000 for field in fields):
                        raise ValueError('Contact fields must be text (up to 10,000 characters).')
                    # Py codes, each with its own partner distribution.
                    codes=entry.get('codes',[])
                    if not isinstance(codes,list) or len(codes)>2000 or any(
                            not isinstance(item,dict) or not isinstance(item.get('code'),str) or not 0<len(item['code'].strip())<=40
                            or not isinstance(item.get('distribution',''),str) or len(item.get('distribution',''))>60 for item in codes):
                        raise ValueError('Each Py code must be 1 to 40 characters with a partner distribution of up to 60.')
                    # Main payer groups: each Main payer with its own country and Py codes.
                    groups=entry.get('groups',[])
                    if not isinstance(groups,list) or len(groups)>100 or any(
                            not isinstance(group,dict) or not isinstance(group.get('main',''),str) or len(group.get('main',''))>40
                            or not isinstance(group.get('country',''),str) or len(group.get('country',''))>120
                            or not isinstance(group.get('codes',[]),list) or len(group.get('codes',[]))>2000
                            or any(not isinstance(item,dict) or not isinstance(item.get('code'),str) or not 0<len(item['code'].strip())<=40
                                   or not isinstance(item.get('distribution',''),str) or len(item.get('distribution',''))>60
                                   for item in group.get('codes',[]))
                            for group in groups):
                        raise ValueError('Each Main payer group needs a Main payer of up to 40 characters, a country of up to 120, and valid Py codes.')
                key=next((name for name in data if name.casefold()==application.casefold()),application)
                data[key]=[{**{field:entry.get(field,'') for field in fields},
                            **({'codes':[{'code':item['code'].strip(),'distribution':item.get('distribution','')} for item in entry['codes']]}
                               if 'codes' in entry else {}),
                            **({'groups':[{'main':group.get('main','').strip(),'country':group.get('country','').strip(),
                                           'codes':[{'code':item['code'].strip(),'distribution':item.get('distribution','')} for item in group.get('codes',[])]}
                                          for group in entry['groups']]}
                               if entry.get('groups') else {})} for entry in entries]
                write_json(path,data)
            return {'applications':data}

    def state(self):
        with self.lock:
            state = {}
            errors = self.profiles()
            folders = read_json(self.root / 'folder_profiles.json', {})
            contacts = read_json(self.root / 'web_data' / 'contacts.json', {})
            controls = read_json(self.root / 'application_controls.json', {})
            canonical={}
            for name in list(errors)+list(folders)+list(contacts)+list(controls):
                canonical.setdefault(name.casefold(),name)
            names = sorted(canonical.values(), key=str.casefold)
            state['applications'] = [
                {'name': name,
                 'control_profile': bool(find_profile(controls,name)),
                 'folder_profile': bool(find_profile(folders, name)),
                 'error_profile': find_profile(errors, name) is not None}
                for name in names
            ]
            return state

    def profile(self, section, application):
        """Return one application's actual stored examples without writing files."""
        sections = {'errors': self.profiles()}
        sections['folders'] = read_json(self.root / 'folder_profiles.json', {})
        sections['controls'] = read_json(self.root / 'application_controls.json', {})
        if section not in sections:
            raise ValueError('Choose errors, folders, or controls.')
        profiles = sections[section]
        canonical = next((name for name in profiles if name.casefold() == application.casefold()), application)
        profile = profiles.get(canonical)
        return {'application': canonical, 'section': section, 'exists': profile is not None,
                'profile': deepcopy(profile)}

    def folder_profile(self, payload):
        """Save locations even when a network drive is temporarily disconnected."""
        application, profile = validate_folder_profile(payload)
        action = payload.get('action')
        if action == 'check':
            files = discover_logs(profile)
            return {'count': len(files), 'files': files[:100], 'truncated': len(files) > 100,
                    'latest_file': latest_log(profile)}
        if action != 'save':
            raise ValueError('Choose save or check.')
        with self.lock:
            path = self.root / 'folder_profiles.json'
            profiles = read_json(path, {})
            canonical = next((name for name in profiles if name.casefold() == application.casefold()), application)
            profiles[canonical] = profile
            write_json(path, profiles)
        return {'application': canonical, 'profile': profile, 'saved': True}

    def configure(self, payload):
        """Manage one section without changing the application's other profiles."""
        section, action = payload.get('section'), payload.get('action')
        filenames = {'errors': 'error_profiles.json', 'folders': 'folder_profiles.json','controls':'application_controls.json'}
        application = str(payload.get('application', '')).strip()
        if section not in filenames or not application or len(application) > 120:
            raise ValueError('Choose a section and an application name (up to 120 characters).')
        with self.lock:
            # Canonicalize names across sections, including newly created applications.
            application = next((a['name'] for a in self.state()['applications']
                                if a['name'].casefold() == application.casefold()), application)
            path = self.root / filenames[section]
            stored = read_json(path, {})
            trash_path = self.root / 'web_data' / 'deleted_profiles.json'
            trash = read_json(trash_path, {})
            key = f'{section}:{application.casefold()}'
            existing = self.profile(section, application)['profile']
            if action == 'delete':
                if existing is None:
                    raise ValueError('That profile no longer exists.')
                trash[key] = {'application': application, 'section': section, 'profile': existing}
                write_json(trash_path, trash)
                stored = {name: value for name, value in stored.items() if name.casefold() != application.casefold()}
                write_json(path, stored)
                return {'application': application, 'deleted': True}
            if action == 'restore':
                if key not in trash:
                    raise ValueError('No deleted profile to restore.')
                profile = trash[key]['profile']
                application = trash[key]['application']
            elif action == 'copy':
                if existing is None:
                    raise ValueError('Select a saved profile to copy.')
                application = str(payload.get('target', '')).strip()
                if not application or len(application) > 120:
                    raise ValueError('Enter a name for the copied application profile.')
                application = next((a['name'] for a in self.state()['applications']
                                    if a['name'].casefold() == application.casefold()), application)
                if self.profile(section, application)['exists']:
                    raise ValueError('That application already has a profile in this section.')
                key = f'{section}:{application.casefold()}'
                profile = existing
            elif action == 'save':
                if payload.get('create') and existing is not None:
                    raise ValueError('This profile already exists. Select it to edit.')
                profile = payload.get('profile')
            else:
                raise ValueError('Choose save, copy, delete, or restore.')
            if not isinstance(profile, dict):
                raise ValueError('A profile must be an object.')
            if section == 'errors':
                validate_rules(profile.get('rules'))
            elif section == 'controls':
                from control_profiles import validate_control_profile
                profile=validate_control_profile(profile)
            else:
                _, profile = validate_folder_profile({'application': application, **profile})
            stored = {name: value for name, value in stored.items() if name.casefold() != application.casefold()}
            stored[application] = deepcopy(profile)
            write_json(path, stored)
            if key in trash:
                del trash[key]
                write_json(trash_path, trash)
            return {'application': application, 'profile': profile, 'saved': True}

    def payers(self, payload=None):
        from payers import PayerDirectory
        return PayerDirectory(self.root).handle(payload)

    def search(self, query, start='', end='', mode='text'):
        from log_search import search_all_logs
        return search_all_logs(self, query, start, end, mode)

    def search_log(self, file):
        from log_search import read_search_file
        return read_search_file(self, file)
