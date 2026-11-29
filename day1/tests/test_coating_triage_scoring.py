import pytest

from day1.multimodal.score_coating_triage import score


REFERENCE = [{'id': 'a', 'label': '复核', 'sha256': 'p1'},
             {'id': 'b', 'label': '未见', 'sha256': 'p2'}]


def response(case, answer):
    return dict(id=case['id'], input_sha256=case['sha256'], alias='model',
                method='policy', policy_sha256='frozen', answer=answer, finish='stop')


def test_missing_and_abstaining_are_in_denominator():
    results = score(REFERENCE, [response(REFERENCE[0], '无法判读')], 'model')
    assert (results['correct'], results['total'], results['actual_responses']) == (0, 2, 1)
    assert results['positive_abstentions'] == 1
    assert results['defects_called_clear'] == 0
    assert results['confusion']['未见']['缺答'] == 1


def test_truncated_correct_label_is_a_failed_request():
    rows = [response(REFERENCE[0], '未见'), dict(response(REFERENCE[1], '未见'), finish='length')]
    result = score(REFERENCE, rows, 'model')
    assert result['defects_called_clear'] == 1
    assert result['confusion']['未见']['运行失败'] == 1
    assert result['correct'] == 0


@pytest.mark.parametrize('change', [
    {'id': 'a'}, {'input_sha256': 'other'}, {'alias': 'other'},
    {'policy_sha256': 'other'}, {'method': 'other'}])
def test_mixed_or_duplicate_runs_cannot_be_scored(change):
    rows = [response(REFERENCE[0], '复核'), dict(response(REFERENCE[1], '未见'), **change)]
    with pytest.raises(ValueError):
        score(REFERENCE, rows, 'model')
