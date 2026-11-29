import json
from pathlib import Path
import pytest
from assistant_app.scripts.restore_knowledge_release import bootstrap,restore,safe_name,load_manifest

@pytest.mark.parametrize('name',['../file','/absolute','a/../b','a\\b','a//b','a/./b','C:drive','nul\x00byte',''])
def test_seed_rejects_unsafe_paths(name):
    with pytest.raises(ValueError):safe_name(name)

@pytest.mark.parametrize('name',['originals/'+'a'*32,'knowledge.sqlite3','preview-plan.json'])
def test_seed_accepts_fixed_relative_paths(name):
    assert safe_name(name)==name

@pytest.mark.parametrize('with_file',[True,False])
def test_restore_never_replaces_any_existing_directory(tmp_path,with_file):
    target=tmp_path/'knowledge';target.mkdir()
    if with_file:(target/'original.txt').write_text('preserve')
    before=list(target.iterdir())
    with pytest.raises(ValueError,match='already exists'):restore(tmp_path/'missing-bundle',target)
    assert list(target.iterdir())==before
    if with_file:assert (target/'original.txt').read_text()=='preserve'

def test_bootstrap_preserves_existing_library_before_reading_untrusted_bundle(tmp_path):
    bundle=tmp_path/'bundle';bundle.mkdir();(bundle/'manifest.json').write_text('untrusted')
    target=tmp_path/'data/knowledge';target.mkdir(parents=True);(target/'original.txt').write_text('existing')
    assert bootstrap(bundle,tmp_path/'data')=={'status':'existing_library_preserved'}
    assert (target/'original.txt').read_text()=='existing'

def test_incomplete_installation_blocks_startup_without_deleting_evidence(tmp_path):
    bundle=tmp_path/'bundle';bundle.mkdir();(bundle/'manifest.json').write_text('{}')
    target=tmp_path/'data/knowledge';target.mkdir(parents=True);marker=target/'.seed-incomplete';marker.write_text('keep evidence')
    with pytest.raises(ValueError,match='incomplete'):bootstrap(bundle,tmp_path/'data')
    assert marker.read_text()=='keep evidence'

def test_missing_bundle_does_not_create_library(tmp_path):
    assert bootstrap(tmp_path/'absent',tmp_path/'data')=={'status':'not_bundled'}
    assert not (tmp_path/'data').exists()

def test_invalid_manifest_fails_before_creating_destination(tmp_path):
    bundle=tmp_path/'bundle';bundle.mkdir();(bundle/'manifest.json').write_text(json.dumps({'contract':'untrusted'}))
    with pytest.raises(ValueError):restore(bundle,tmp_path/'new/knowledge')
    assert not (tmp_path/'new').exists()
