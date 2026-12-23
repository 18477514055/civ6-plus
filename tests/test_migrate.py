from contextlib import closing
import sqlite3
import pytest
from civ_mcp.migrate import migrate


def test_staged_additive_import(tmp_path):
    src,dst=tmp_path/'legacy',tmp_path/'new'
    (src/'presets').mkdir(parents=True)
    (src/'plus/plans').mkdir(parents=True)
    (src/'plus/plans/old.json').write_text('{}')
    (src/'presets/p_local.json').write_text('{}')
    (src/'last_config.json').write_text('{"test":1}')
    with closing(sqlite3.connect(src/'plus/observations.sqlite3')) as db:
        db.execute('create table turns(turn integer)')
        db.execute('insert into turns values(55)');db.commit()
    assert len(migrate(src,dst)['items'])==3 and not dst.exists()
    dst.mkdir(); (dst/'last_config.json').write_text('{}')
    assert migrate(src,dst,True)['items'][0]['result']=='skipped_existing'
    assert (dst/'last_config.json').read_text()=='{}' and (dst/'presets/p_local.json').is_file()
    assert not (dst/'plus/plans').exists()
    with closing(sqlite3.connect(dst/'plus/observations.sqlite3')) as db:
        assert db.execute('select * from turns').fetchall()==[(55,)]
    assert all(row['result']=='skipped_existing' for row in migrate(src,dst,True)['items'])
    with pytest.raises(ValueError):migrate(src,src,True)
