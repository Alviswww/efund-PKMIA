from types import SimpleNamespace

import pytest

from pkmia import config
from pkmia.retrieval_ablation import parse_args


def test_rerank_model_loads_from_dotenv_without_enabling_requests(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'ROOT', tmp_path)
    monkeypatch.delenv('PKMIA_RERANK_MODEL', raising=False)
    (tmp_path / '.env').write_text('PKMIA_RERANK_MODEL=example-reranker\n')
    settings = config.Settings.load()
    args = parse_args(settings, [])
    assert settings.rerank_model == args.rerank_model == 'example-reranker'
    assert not args.with_rerank


@pytest.mark.parametrize(('model', 'argv', 'expected'), [
    ('env-reranker', ['--with-rerank'], 'env-reranker'),
    ('env-reranker', ['--with-rerank', '--rerank-model', 'cli-reranker'], 'cli-reranker'),
    ('', ['--with-rerank', '--rerank-model', 'cli-reranker'], 'cli-reranker'),
    ('', [], ''),
    ('', ['--with-rerank', '--lexical-only'], ''),
])
def test_rerank_config_precedence_and_opt_in(model, argv, expected):
    assert parse_args(SimpleNamespace(rerank_model=model), argv).rerank_model == expected


@pytest.mark.parametrize('argv', [
    ['--with-rerank'],
    ['--with-rerank', '--rerank-model', '   '],
])
def test_missing_rerank_model_fails_before_experiment(argv):
    with pytest.raises(SystemExit) as error:
        parse_args(SimpleNamespace(rerank_model=''), argv)
    assert error.value.code == 2
