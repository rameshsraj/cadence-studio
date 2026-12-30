"""Local English filename translation. Only model setup needs a network connection."""
import json
import re
from functools import lru_cache
from pathlib import Path

from text_unidecode import unidecode

MODEL = 'jncraton/m2m100_418M-ct2-int8'
REVISION = '7c1b2620a4e58dacecbd8bf89cfd6da7eb9eb7b0'
FILES = ['config.json', 'model.bin', 'sentencepiece.bpe.model', 'shared_vocabulary.json']


def model_dir(offline=True):
    from huggingface_hub import snapshot_download
    path = Path(snapshot_download(MODEL, revision=REVISION, allow_patterns=FILES,
                                  local_files_only=offline, token=False))
    if not all((path / name).is_file() for name in FILES):
        raise FileNotFoundError('Incomplete translation model')
    return path


@lru_cache(maxsize=1)
def translator():
    import ctranslate2
    import sentencepiece
    path = model_dir()
    tokenizer = sentencepiece.SentencePieceProcessor(model_file=str(path / 'sentencepiece.bpe.model'))
    engine = ctranslate2.Translator(str(path), device='cpu', compute_type='int8', intra_threads=4)
    vocabulary = json.loads((path / 'shared_vocabulary.json').read_text(encoding='utf-8'))
    markers = {token for token in vocabulary if token.startswith('__')}
    return tokenizer, engine, markers


def translate(title):
    from fast_langdetect import detect
    prediction = detect(title, model='lite')[0]
    lang = prediction['lang']
    if lang == 'en' or (title.isascii() and prediction['score'] < .35):
        return title
    tokenizer, engine, markers = translator()
    marker = f'__{lang}__'
    if marker not in markers:
        return title
    tokens = [marker, *tokenizer.encode(title, out_type=str)[:256], '</s>']
    result = engine.translate_batch([tokens], target_prefix=[['__en__']], beam_size=3,
                                    max_decoding_length=128, no_repeat_ngram_size=3)[0]
    return tokenizer.decode(result.hypotheses[0][1:])


@lru_cache(maxsize=256)
def english_title(title):
    title = ' '.join(title.split())
    try:
        translated = translate(title) if any(c.isalpha() for c in title) else title
    except Exception:
        # A missing model or unsupported CPU must not discard a completed export.
        translated = title
    for text in (translated, title):
        name = unidecode(text).replace('[?]', '')
        name = re.sub(r'[^a-zA-Z0-9 ._&()+,\x27!-]+', ' ', name)
        if re.search('[a-zA-Z0-9]', name):
            return ' '.join(name.split()).strip(' .')
    return 'Media'


if __name__ == '__main__':
    try:
        model_dir()
    except OSError:
        print('Setting up offline English translation (about 494 MB)…')
        model_dir(offline=False)