"""Check the first NEV curation and export developer-only smoke inputs locally."""
import argparse
import json
from pathlib import Path
import shutil
import tarfile

from verify import ROOT, filehash, lines, load_records, verified_rows, verify_text, verify_vision


def write_json(path, value):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write('\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='New local report directory')
    args = parser.parse_args()
    source = ROOT / 'data/automotive/curation-20261123-v1'
    text_report, vision_report = verify_text(source), verify_vision(source)
    if text_report['approval_scope'] != 'developer_only':
        raise ValueError('Unexpected scope for the frozen candidate')
    source_rows = list(lines(source / 'vision/train.metadata.jsonl'))
    diagrams = [row for row in source_rows if row['source_family'] == 'nev-original-training-diagrams']
    if not diagrams or any(row['split'] != 'train' or not row['allow_training'] for row in diagrams):
        raise ValueError('The vision smoke subset must be original development training diagrams')

    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False, mode=0o700)
    package = output / 'gpu-inputs'
    text = package / 'text'
    vision = package / 'vision'
    text.mkdir(parents=True)
    vision.mkdir()
    for name in ('train.messages.jsonl', 'train.provenance.jsonl'):
        shutil.copyfile(source / 'text' / name, text / name)
    manifest = json.loads((source / 'text/dataset-manifest.json').read_text(encoding='utf-8'))
    manifest.update(validation_rows=0, test_rows=0, export_purpose='developer_smoke_train_only')
    write_json(text / 'dataset-manifest.json', manifest)
    verified_rows(text)

    with (vision / 'train.metadata.jsonl').open('x', encoding='utf-8') as stream:
        for row in diagrams:
            for item in row['images']:
                relative = Path(item['path'])
                image = vision / relative
                image.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source / 'vision' / relative, image)
            stream.write(json.dumps(row, ensure_ascii=False) + '\n')
    load_records(vision / 'train.metadata.jsonl', allow_unreviewed=True)

    files = {path.relative_to(package).as_posix(): filehash(path)
             for path in sorted(package.rglob('*')) if path.is_file()}
    write_json(package / 'export-manifest.json', {
        'scope': 'developer_smoke_train_only', 'expert_reviewed': False,
        'text_rows': manifest['train_rows'], 'vision_original_diagrams': len(diagrams),
        'files': files,
    })
    archive = output / 'gpu-smoke-inputs.tar.gz'
    with tarfile.open(archive, 'x:gz') as bundle:
        bundle.add(package, arcname='gpu-inputs')
    with tarfile.open(archive, 'r:gz') as bundle:
        contents = sorted(member.name for member in bundle.getmembers() if member.isfile())
    expected = sorted('gpu-inputs/' + name for name in [*files, 'export-manifest.json'])
    if contents != expected:
        raise ValueError('Archive differs from the staged input manifest')
    with (output / 'gpu-smoke-inputs.tar.gz.sha256').open('x', encoding='utf-8') as stream:
        stream.write(f'{filehash(archive)}  {archive.name}\n')
    write_json(output / 'preflight.json', {
        'source': source.relative_to(ROOT).as_posix(), 'text': text_report, 'vision': vision_report,
        'smoke_text_rows': manifest['train_rows'], 'smoke_visual_rows': len(diagrams),
        'archive_sha256': filehash(archive), 'official_tokenizer_executed': False,
        'cuda_executed': False, 'training_executed': False,
    })
    print(output)


if __name__ == '__main__':
    main()
