"""Create local credentials once; never print secrets or overwrite existing files."""
import argparse
from pathlib import Path
import secrets


def setup(root):
    root.mkdir(parents=True,exist_ok=True)
    directory=root/'.secrets'
    directory.mkdir(mode=0o700,exist_ok=True)
    directory.chmod(0o700)
    def create(name,value):
        path=directory/name
        if not path.exists():
            with path.open('x',encoding='utf-8') as stream:
                path.chmod(0o600)
                stream.write(value+'\n')
        return path.read_text().strip()
    password=create('db_password',secrets.token_hex(32))
    create('db_url',f'postgresql://digest:{password}@db:5432/digest')
    create('api_token',secrets.token_urlsafe(32))
    create('openai_key','')
    create('dart_key','')
    if not (root/'.env').exists():
        template=Path(__file__).resolve().parents[1]/'.env.example'
        (root/'.env').write_text(template.read_text(),encoding='utf-8')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory',type=Path,default=Path(__file__).resolve().parents[1])
    setup(parser.parse_args().directory)
    print('Digest initialized. Put your OpenAI key in .secrets/openai_key. Then run docker compose up -d --build.')
