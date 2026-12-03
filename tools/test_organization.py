# SPDX-License-Identifier: AGPL-3.0-only
import sys
from test_design_catalog import main


def scenario(req, key, work, maria):
    assert maria
    path = '/organization'
    assert req(path)[0] == req(path, key)[0] == 403
    terms = req('/consent', key)[1]
    assert req('/consent', key, dict(version=terms['version'], sequence=terms['sequence'], decision='accept'))[0] == 200
    code, rows = req(path, key)
    assert code == 200 and req(path)[0] == req(path, key, {})[0] == 403
    by_label = {row['label']: row for row in rows}
    assert not any(name.startswith('Invisible') for name in by_label)
    assert by_label['Fixture child']['parent'] == by_label['Fixture main']['id']
    project = by_label['Fixture project']
    assert project['parent'] == by_label['Fixture child']['id']
    assert by_label['Fixture agent']['parent'] == project['id']
    assert any(item['id'] == project['thread_id'] for item in req('/state', key)[1]['item'])
    print('PASS organization: real paired HTTP and consent, current owner, unit tree, project, thread and agent; foreign rows hidden, anonymous and POST denied.')


if __name__ == '__main__':
    main(sys.argv[1], scenario)
