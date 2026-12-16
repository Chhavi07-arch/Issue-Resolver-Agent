"""In-memory GitHub HTTP simulation, including accepted writes with lost responses."""
import base64

import httpx

ORIGINAL = 'def get_last(items):\n    return items[len(items)]\n'


class FakeGitHub:
    def __init__(self, lost_response=None, deny=False):
        self.files = {'main': {'app.py': ORIGINAL}}
        self.heads = {'main': 'base'}
        self.commits = []
        self.prs = []
        self.comments = []
        self.writes = []
        self.lost_response = lost_response
        self.deny = deny

    def handle(self, request):
        import json
        path = request.url.path
        prefix = '/repos/Chhavi07-arch/issueops-sandbox'
        relative = path.removeprefix(prefix)
        params = dict(request.url.params)
        method = request.method
        body = json.loads(request.content) if request.content else {}
        if self.deny:
            return httpx.Response(403, json={'message': 'Resource not accessible by integration'})
        if method == 'GET':
            if relative == '':
                data = {'default_branch': 'main'}
            elif relative.startswith('/git/ref/heads/'):
                branch = relative.removeprefix('/git/ref/heads/')
                if branch not in self.heads:
                    return httpx.Response(404, json={})
                data = {'object': {'sha': self.heads[branch]}}
            elif relative.startswith('/git/trees/'):
                data = {'tree': [{'path': 'app.py', 'type': 'blob', 'mode': '100644'}]}
            elif relative.startswith('/contents/'):
                ref = params['ref']
                ref = 'main' if ref == 'base' else ref
                content = self.files[ref][relative.removeprefix('/contents/')]
                data = {'type': 'file', 'encoding': 'base64', 'sha': str(hash(content)),
                        'content': base64.b64encode(content.encode()).decode()}
            elif relative == '/commits':
                data = []
            elif path.startswith('/search/'):
                data = {'items': []}
            elif relative == '/pulls':
                data = self.prs
            elif relative.endswith('/comments'):
                data = self.comments
            elif relative.startswith('/compare/'):
                data = {'behind_by': 0, 'total_commits': len(self.commits), 'commits': self.commits}
            else:
                raise AssertionError(f'Unexpected read {path}')
            return httpx.Response(200, json=data)
        self.writes.append((method, relative))
        if relative == '/git/refs':
            branch = body['ref'].removeprefix('refs/heads/')
            assert branch not in self.heads
            self.heads[branch] = body['sha']
            self.files[branch] = dict(self.files['main'])
            data = {'ref': body['ref']}
            operation = 'branch'
        elif relative.startswith('/contents/'):
            branch = body['branch']
            file = relative.removeprefix('/contents/')
            assert body['sha'] == str(hash(self.files[branch][file]))
            self.files[branch][file] = base64.b64decode(body['content']).decode()
            self.heads[branch] = f'commit-{len(self.commits) + 1}'
            self.commits.append({'commit': {'message': body['message']}})
            data = {'commit': {'sha': self.heads[branch]}}
            operation = 'commit'
        elif relative == '/pulls':
            assert not self.prs
            data = {**body, 'number': 1, 'state': 'open', 'html_url': 'https://github.com/fixture/simulated/pull/1'}
            self.prs.append(data)
            operation = 'pr'
        elif relative.endswith('/comments'):
            data = {**body, 'html_url': 'https://github.com/fixture/simulated/issues/42#issuecomment-1'}
            self.comments.append(data)
            operation = 'comment'
        else:
            raise AssertionError(f'Unexpected write {path}')
        if operation == self.lost_response:
            self.lost_response = None
            raise httpx.ReadTimeout('Simulated response lost after server accepted write', request=request)
        return httpx.Response(201, json=data)
