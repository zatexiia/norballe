#!/usr/bin/env python3
"""
Génère le site statique pour GitHub Pages.

Usage  : venv\Scripts\python.exe freeze.py
Publier: git add docs/ && git commit -m "maj stats" && git push

Première fois sur GitHub:
  Settings → Pages → Source: main → /docs
"""
import os, re, shutil, sqlite3

DATABASE = 'norballe.db'
OUT      = 'docs'

from app import app, init_db


# ─── Réécriture des liens Flask → liens relatifs flat ─────────────────────────

URL_MAP = {
    '/':             'index.html',
    '/leaderboard':  'leaderboard.html',
    '/matches':      'matches.html',
    '/head-to-head': 'head-to-head.html',
    '/joueurs':      'joueurs.html',
}

def fix_links(html_bytes):
    html = html_bytes.decode('utf-8', errors='replace')

    def rewrite(m):
        url = m.group(1)
        if url in URL_MAP:
            return f'href="{URL_MAP[url]}"'
        if re.match(r'^/player/\d+$', url):
            return f'href="player-{url.split("/")[2]}.html"'
        if re.match(r'^/team/\d+$', url):
            return f'href="team-{url.split("/")[2]}.html"'
        if re.match(r'^/match/\d+$', url):
            return f'href="match-{url.split("/")[2]}.html"'
        return f'href="{url}"'   # liens edit/admin → gardés tels quels (404 sur le site statique = normal)

    html = re.sub(r'href="(/[^"#]*)"', rewrite, html)

    # Chemins des assets
    for prefix in ('href', 'src', 'action'):
        html = html.replace(f'{prefix}="/static/',  f'{prefix}="static/')
        html = html.replace(f'{prefix}="/uploads/', f'{prefix}="uploads/')

    # Cacher les éléments "local-only" et ajouter un bandeau lecture seule
    static_inject = (
        '<style>'
        '.local-only{display:none!important}'
        '.static-banner{display:block!important}'
        '</style>'
        '<div class="static-banner" style="display:none">'
        'Site public — lecture seule</div>'
    )
    html = html.replace('</head>', static_inject + '</head>', 1)

    return html.encode('utf-8')


# ─── Générateur ───────────────────────────────────────────────────────────────

def db_ids(query):
    conn = sqlite3.connect(DATABASE)
    ids  = [r[0] for r in conn.execute(query).fetchall()]
    conn.close()
    return ids


def save(client, url, filename):
    r = client.get(url)
    if r.status_code == 200:
        path = os.path.join(OUT, filename)
        with open(path, 'wb') as f:
            f.write(fix_links(r.data))
        print(f'  OK  {url}')
    else:
        print(f'  !!  {url}  ({r.status_code})')


def main():
    init_db()

    # Nettoyage
    if os.path.exists(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT)

    print('Génération du site statique...\n')

    with app.test_client() as c:
        # Pages principales
        save(c, '/',             'index.html')
        save(c, '/leaderboard',  'leaderboard.html')
        save(c, '/matches',      'matches.html')
        save(c, '/head-to-head', 'head-to-head.html')
        save(c, '/joueurs',      'joueurs.html')

        # Équipes
        for tid in db_ids('SELECT id FROM teams'):
            save(c, f'/team/{tid}', f'team-{tid}.html')

        # Joueurs actifs
        for pid in db_ids('SELECT id FROM players WHERE active=1'):
            save(c, f'/player/{pid}', f'player-{pid}.html')

        # Matchs
        for mid in db_ids('SELECT id FROM matches ORDER BY id'):
            save(c, f'/match/{mid}', f'match-{mid}.html')

    # Assets statiques
    shutil.copytree('static',  os.path.join(OUT, 'static'))
    if os.path.exists('uploads'):
        shutil.copytree('uploads', os.path.join(OUT, 'uploads'))

    count = sum(1 for f in os.listdir(OUT) if f.endswith('.html'))
    print(f'\n{count} pages generees dans {OUT}/')
    print('\nPour publier:')
    print('  git add docs/')
    print('  git commit -m "maj stats"')
    print('  git push')


if __name__ == '__main__':
    main()
