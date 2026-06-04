import os
import io
import csv
import sqlite3
import json
import shutil
from datetime import datetime
from flask import (Flask, render_template, request, redirect, url_for,
                   flash, jsonify, send_from_directory, g, Response)
from werkzeug.utils import secure_filename

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE = os.path.join(BASE_DIR, 'norballe.db')
UPLOAD_FOLDER = os.path.join(BASE_DIR, 'uploads')
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp'}

app = Flask(__name__, template_folder='templates', static_folder='static')
app.secret_key = 'norballe_2024_secret'
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['MAX_CONTENT_LENGTH'] = 20 * 1024 * 1024


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------

def get_db():
    if 'db' not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
        g.db.execute('PRAGMA foreign_keys = ON')
    return g.db


@app.teardown_appcontext
def close_db(e=None):
    db = g.pop('db', None)
    if db is not None:
        db.close()


def init_db():
    db = sqlite3.connect(DATABASE)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    db.executescript('''
        CREATE TABLE IF NOT EXISTS config (
            key TEXT PRIMARY KEY,
            value TEXT
        );

        CREATE TABLE IF NOT EXISTS teams (
            id   INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            abbr TEXT,
            color TEXT DEFAULT "#3b82f6",
            logo_path TEXT
        );

        CREATE TABLE IF NOT EXISTS players (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            team_id    INTEGER NOT NULL REFERENCES teams(id),
            name       TEXT NOT NULL,
            number     TEXT,
            position   TEXT,
            photo_path TEXT,
            active     INTEGER DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS matches (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            date         TEXT NOT NULL,
            home_team_id INTEGER NOT NULL REFERENCES teams(id),
            away_team_id INTEGER NOT NULL REFERENCES teams(id),
            home_score   INTEGER DEFAULT 0,
            away_score   INTEGER DEFAULT 0,
            innings      INTEGER DEFAULT 7,
            notes        TEXT,
            photo_path   TEXT,
            created_at   TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS player_stats (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            player_id INTEGER NOT NULL REFERENCES players(id),
            match_id  INTEGER NOT NULL REFERENCES matches(id),
            ab        INTEGER DEFAULT 0,
            singles   INTEGER DEFAULT 0,
            doubles   INTEGER DEFAULT 0,
            triples   INTEGER DEFAULT 0,
            hr        INTEGER DEFAULT 0,
            rbi       INTEGER DEFAULT 0,
            runs      INTEGER DEFAULT 0,
            bb        INTEGER DEFAULT 0,
            so        INTEGER DEFAULT 0,
            sb        INTEGER DEFAULT 0,
            hbp       INTEGER DEFAULT 0,
            sac       INTEGER DEFAULT 0,
            errors    INTEGER DEFAULT 0,
            putouts   INTEGER DEFAULT 0,
            assists   INTEGER DEFAULT 0,
            UNIQUE(player_id, match_id)
        );

        CREATE TABLE IF NOT EXISTS at_bats (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            player_id INTEGER NOT NULL REFERENCES players(id),
            match_id  INTEGER NOT NULL REFERENCES matches(id),
            seq       INTEGER NOT NULL DEFAULT 1,
            result    TEXT NOT NULL DEFAULT 'OUT'
        );

        CREATE TABLE IF NOT EXISTS inning_scores (
            id       INTEGER PRIMARY KEY AUTOINCREMENT,
            match_id INTEGER NOT NULL REFERENCES matches(id),
            team_id  INTEGER NOT NULL REFERENCES teams(id),
            inning   INTEGER NOT NULL,
            runs     INTEGER DEFAULT 0,
            UNIQUE(match_id, team_id, inning)
        );
    ''')

    # Seed teams
    if db.execute('SELECT COUNT(*) FROM teams').fetchone()[0] == 0:
        db.execute("INSERT INTO teams (name, abbr, color) VALUES ('Mythes et Légendes', 'ML', '#8b5cf6')")
        db.execute("INSERT INTO teams (name, abbr, color) VALUES ('Mittes Jaegers', 'MJ', '#ef4444')")

    # Add Subs team if missing
    if not db.execute("SELECT 1 FROM teams WHERE abbr='SUB'").fetchone():
        db.execute("INSERT INTO teams (name, abbr, color) VALUES ('Subs', 'SUB', '#6b7280')")

    # Migration: add sub_for_team_id column if missing
    try:
        db.execute('ALTER TABLE player_stats ADD COLUMN sub_for_team_id INTEGER')
    except Exception:
        pass

    db.commit()
    db.close()


# ---------------------------------------------------------------------------
# Stat helpers
# ---------------------------------------------------------------------------

def calc_batting(stats):
    """Add computed batting fields to a stats dict."""
    ab = stats.get('ab', 0) or 0
    h  = (stats.get('singles', 0) or 0) + (stats.get('doubles', 0) or 0) + \
         (stats.get('triples', 0) or 0) + (stats.get('hr', 0) or 0)
    bb = stats.get('bb', 0) or 0

    stats['hits'] = h
    stats['avg']  = f'{h/ab:.3f}' if ab > 0 else '.000'

    obp_den = ab + bb
    stats['obp'] = f'{(h + bb) / obp_den:.3f}' if obp_den > 0 else '.000'

    tb = (stats.get('singles', 0) or 0) + \
         2 * (stats.get('doubles', 0) or 0) + \
         3 * (stats.get('triples', 0) or 0) + \
         4 * (stats.get('hr', 0) or 0)
    stats['slg'] = f'{tb / ab:.3f}' if ab > 0 else '.000'
    stats['ops'] = f'{float(stats["obp"]) + float(stats["slg"]):.3f}'
    return stats


def player_career(player_id):
    db = get_db()
    row = db.execute('''
        SELECT
            SUM(ab) ab, SUM(singles) singles, SUM(doubles) doubles,
            SUM(triples) triples, SUM(hr) hr, SUM(rbi) rbi,
            SUM(runs) runs, SUM(bb) bb, SUM(so) so, SUM(sb) sb,
            SUM(hbp) hbp, SUM(sac) sac,
            SUM(errors) errors, SUM(putouts) putouts, SUM(assists) assists,
            COUNT(match_id) gp
        FROM player_stats WHERE player_id = ?
    ''', (player_id,)).fetchone()
    if row is None:
        return {}
    d = dict(row)
    return calc_batting(d)


def team_record(team_id):
    db = get_db()
    wins = db.execute('''
        SELECT COUNT(*) FROM matches
        WHERE (home_team_id=? AND home_score>away_score)
           OR (away_team_id=? AND away_score>home_score)
    ''', (team_id, team_id)).fetchone()[0]
    losses = db.execute('''
        SELECT COUNT(*) FROM matches
        WHERE (home_team_id=? AND home_score<away_score)
           OR (away_team_id=? AND away_score<home_score)
    ''', (team_id, team_id)).fetchone()[0]
    ties = db.execute('''
        SELECT COUNT(*) FROM matches
        WHERE (home_team_id=? OR away_team_id=?)
          AND home_score=away_score
    ''', (team_id, team_id)).fetchone()[0]
    return wins, losses, ties


def team_batting_totals(team_id):
    db = get_db()
    row = db.execute('''
        SELECT
            SUM(ps.ab) ab, SUM(ps.singles) singles, SUM(ps.doubles) doubles,
            SUM(ps.triples) triples, SUM(ps.hr) hr, SUM(ps.rbi) rbi,
            SUM(ps.runs) runs, SUM(ps.bb) bb, SUM(ps.so) so, SUM(ps.sb) sb,
            SUM(ps.hbp) hbp, SUM(ps.sac) sac,
            COUNT(DISTINCT ps.match_id) gp
        FROM player_stats ps
        JOIN players p ON ps.player_id = p.id
        WHERE p.team_id = ?
    ''', (team_id,)).fetchone()
    if row is None:
        return {}
    return calc_batting(dict(row))


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def save_upload(file, subfolder):
    if file and allowed_file(file.filename):
        filename = secure_filename(file.filename)
        ts = datetime.now().strftime('%Y%m%d%H%M%S_')
        filename = ts + filename
        path = os.path.join(UPLOAD_FOLDER, subfolder, filename)
        file.save(path)
        return os.path.join(subfolder, filename).replace('\\', '/')
    return None


def get_config(key, default=''):
    db = get_db()
    row = db.execute('SELECT value FROM config WHERE key=?', (key,)).fetchone()
    return row['value'] if row else default


def _recompute_match_score(db, match_id):
    """Recompute home/away score from TC+HR in at_bats table, matched by player team_id."""
    m = db.execute('SELECT home_team_id, away_team_id FROM matches WHERE id=?', (match_id,)).fetchone()
    if not m:
        return
    rows = db.execute('''
        SELECT a.result, p.team_id
        FROM at_bats a JOIN players p ON a.player_id = p.id
        WHERE a.match_id = ? AND a.result IN ('TC','HR')
    ''', (match_id,)).fetchall()
    home_score = sum(1 for r in rows if r['team_id'] == m['home_team_id'])
    away_score = sum(1 for r in rows if r['team_id'] == m['away_team_id'])
    db.execute('UPDATE matches SET home_score=?, away_score=? WHERE id=?',
               (home_score, away_score, match_id))


def _save_at_bats(db, match_id, at_bats_json_str):
    """Parse at_bats JSON, persist raw at_bats, recompute player_stats.
    TC (tour complet) = player scored a run; HR also implies a run scored."""
    COUNTS_AS_AB = {'1B', '2B', '3B', 'HR', 'OUT', 'K', 'R1', 'R2', 'R3', 'RM', 'VOL'}  # TC not an AB
    try:
        at_bats_data = json.loads(at_bats_json_str or '{}')
    except (json.JSONDecodeError, TypeError):
        at_bats_data = {}

    db.execute('DELETE FROM at_bats WHERE match_id=?', (match_id,))

    for player_id_str, results in at_bats_data.items():
        try:
            player_id = int(player_id_str)
        except (ValueError, TypeError):
            continue
        results = [r for r in (results or []) if r]
        if not results:
            continue

        ab      = sum(1 for r in results if r in COUNTS_AS_AB)
        singles = sum(1 for r in results if r == '1B')
        doubles = sum(1 for r in results if r == '2B')
        triples = sum(1 for r in results if r == '3B')
        hr      = sum(1 for r in results if r == 'HR')
        bb      = sum(1 for r in results if r == 'BB')
        so      = sum(1 for r in results if r == 'K')
        runs    = sum(1 for r in results if r in ('TC', 'HR'))

        if ab + bb + runs > 0:
            existing = db.execute(
                'SELECT rbi, sb, hbp, sac, errors, putouts, assists FROM player_stats WHERE player_id=? AND match_id=?',
                (player_id, match_id)
            ).fetchone()
            rbi     = (existing['rbi']     or 0) if existing else 0
            sb      = (existing['sb']      or 0) if existing else 0
            hbp     = (existing['hbp']     or 0) if existing else 0
            sac     = (existing['sac']     or 0) if existing else 0
            errors  = (existing['errors']  or 0) if existing else 0
            putouts = (existing['putouts'] or 0) if existing else 0
            assists = (existing['assists'] or 0) if existing else 0

            db.execute('''
                INSERT OR REPLACE INTO player_stats
                (player_id, match_id, ab, singles, doubles, triples, hr, bb, so,
                 rbi, runs, sb, hbp, sac, errors, putouts, assists)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ''', (player_id, match_id, ab, singles, doubles, triples, hr, bb, so,
                  rbi, runs, sb, hbp, sac, errors, putouts, assists))

        for seq, result in enumerate(results, 1):
            db.execute('INSERT INTO at_bats (player_id, match_id, seq, result) VALUES (?,?,?,?)',
                       (player_id, match_id, seq, result))


# ---------------------------------------------------------------------------
# Routes — Dashboard
# ---------------------------------------------------------------------------

@app.route('/')
def dashboard():
    db = get_db()
    season = request.args.get('season', '')
    seasons = [r[0] for r in db.execute(
        "SELECT DISTINCT strftime('%Y', date) FROM matches ORDER BY 1 DESC"
    ).fetchall()]
    season_where = f"AND strftime('%Y', m.date)='{season}'" if season else ''
    teams = db.execute('SELECT * FROM teams').fetchall()

    team_data = []
    for t in teams:
        w, l, ties = team_record(t['id'])
        totals = team_batting_totals(t['id'])
        team_data.append({'team': dict(t), 'wins': w, 'losses': l, 'ties': ties, 'totals': totals})

    recent_matches = db.execute('''
        SELECT m.*, ht.name home_name, ht.abbr home_abbr, ht.color home_color,
                     at.name away_name, at.abbr away_abbr, at.color away_color
        FROM matches m
        JOIN teams ht ON m.home_team_id = ht.id
        JOIN teams at ON m.away_team_id = at.id
        ORDER BY m.date DESC, m.id DESC LIMIT 5
    ''').fetchall()

    # League leaders (min 1 AB)
    leaders_avg = db.execute('''
        SELECT p.id, p.name, p.photo_path, t.name team_name, t.color,
               SUM(ps.ab) ab,
               SUM(ps.singles+ps.doubles+ps.triples+ps.hr) hits
        FROM player_stats ps
        JOIN players p ON ps.player_id = p.id
        JOIN teams t ON p.team_id = t.id
        GROUP BY ps.player_id HAVING ab >= 3
        ORDER BY (CAST(hits AS REAL)/ab) DESC LIMIT 5
    ''').fetchall()

    leaders_hr = db.execute('''
        SELECT p.id, p.name, p.photo_path, t.name team_name, t.color, SUM(ps.hr) hr
        FROM player_stats ps
        JOIN players p ON ps.player_id = p.id
        JOIN teams t ON p.team_id = t.id
        GROUP BY ps.player_id ORDER BY hr DESC LIMIT 5
    ''').fetchall()

    leaders_runs = db.execute('''
        SELECT p.id, p.name, p.photo_path, t.name team_name, t.color, SUM(ps.runs) runs
        FROM player_stats ps
        JOIN players p ON ps.player_id = p.id
        JOIN teams t ON p.team_id = t.id
        GROUP BY ps.player_id ORDER BY runs DESC LIMIT 5
    ''').fetchall()

    def add_avg(rows):
        result = []
        for r in rows:
            d = dict(r)
            ab = d.get('ab', 0) or 0
            hits = d.get('hits', 0) or 0
            d['avg'] = f'{hits/ab:.3f}' if ab > 0 else '.000'
            result.append(d)
        return result

    # Chart comparatif ML vs MJ
    chart_labels = ['Moy. au bâton', 'CC', 'PP', 'Points', 'BV']
    chart_team_data = []
    for td in team_data:
        t = td['totals']
        chart_team_data.append({
            'name':  td['team']['name'],
            'color': td['team']['color'],
            'vals': [
                round(float(t.get('avg', '0') or 0), 3),
                int(t.get('hr', 0) or 0),
                int(t.get('rbi', 0) or 0),
                int(t.get('runs', 0) or 0),
                int(t.get('sb', 0) or 0),
            ]
        })

    return render_template('dashboard.html',
                           team_data=team_data,
                           recent_matches=recent_matches,
                           leaders_avg=add_avg(leaders_avg),
                           leaders_hr=leaders_hr,
                           leaders_runs=leaders_runs,
                           seasons=seasons,
                           current_season=season,
                           chart_labels=chart_labels,
                           chart_team_data=chart_team_data)


# ---------------------------------------------------------------------------
# Routes — Players roster (page globale)
# ---------------------------------------------------------------------------

@app.route('/joueurs')
def joueurs():
    db = get_db()
    main_teams = [dict(t) for t in db.execute("SELECT * FROM teams WHERE abbr != 'SUB' ORDER BY id").fetchall()]
    sub_team   = db.execute("SELECT * FROM teams WHERE abbr='SUB'").fetchone()
    sub_team   = dict(sub_team) if sub_team else None

    all_players = db.execute('''
        SELECT p.*, t.name team_name, t.color team_color, t.abbr team_abbr
        FROM players p JOIN teams t ON p.team_id = t.id
        ORDER BY t.abbr='SUB', t.id, p.name
    ''').fetchall()
    players_data = []
    for p in all_players:
        career = player_career(p['id'])
        d = dict(p)
        d.update(career)
        players_data.append(d)
    return render_template('joueurs.html', teams=main_teams, sub_team=sub_team, players=players_data)


@app.route('/joueurs/add', methods=['POST'])
def joueur_add():
    db = get_db()
    name    = request.form.get('name', '').strip()
    team_id = request.form.get('team_id')
    if not name or not team_id:
        flash('Nom et équipe obligatoires.', 'error')
        return redirect(url_for('joueurs'))
    db.execute('INSERT INTO players (team_id, name) VALUES (?,?)', (team_id, name))
    db.commit()
    flash(f'{name} ajouté.', 'success')
    return redirect(url_for('joueurs'))


# ---------------------------------------------------------------------------
# Routes — Teams
# ---------------------------------------------------------------------------

@app.route('/team/<int:team_id>')
def team(team_id):
    db = get_db()
    t = db.execute('SELECT * FROM teams WHERE id=?', (team_id,)).fetchone()
    if not t:
        flash('Équipe introuvable.', 'error')
        return redirect(url_for('dashboard'))

    players = db.execute('SELECT * FROM players WHERE team_id=? ORDER BY number, name', (team_id,)).fetchall()

    player_stats_list = []
    for p in players:
        career = player_career(p['id'])
        career['player'] = dict(p)
        player_stats_list.append(career)

    totals = team_batting_totals(team_id)
    w, l, ties = team_record(team_id)

    matches = db.execute('''
        SELECT m.*, ht.name home_name, ht.abbr home_abbr, ht.color home_color,
                     at.name away_name, at.abbr away_abbr, at.color away_color
        FROM matches m
        JOIN teams ht ON m.home_team_id = ht.id
        JOIN teams at ON m.away_team_id = at.id
        WHERE m.home_team_id=? OR m.away_team_id=?
        ORDER BY m.date DESC
    ''', (team_id, team_id)).fetchall()

    other_teams = [dict(r) for r in db.execute("SELECT * FROM teams WHERE id != ?", (team_id,)).fetchall()]

    return render_template('team.html', team=dict(t), players=player_stats_list,
                           totals=totals, wins=w, losses=l, ties=ties,
                           matches=matches, other_teams=other_teams)


@app.route('/team/<int:team_id>/player/add', methods=['GET', 'POST'])
def player_add(team_id):
    db = get_db()
    t = db.execute('SELECT * FROM teams WHERE id=?', (team_id,)).fetchone()
    if not t:
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        name     = request.form.get('name', '').strip()
        number   = request.form.get('number', '').strip()
        position = request.form.get('position', '').strip()
        if not name:
            flash('Le nom est obligatoire.', 'error')
            return render_template('player_edit.html', team=dict(t), player=None)

        photo_path = save_upload(request.files.get('photo'), 'players')
        db.execute(
            'INSERT INTO players (team_id, name, number, position, photo_path) VALUES (?,?,?,?,?)',
            (team_id, name, number or None, position or None, photo_path)
        )
        db.commit()
        flash(f'{name} ajouté à {t["name"]}.', 'success')
        return redirect(url_for('team', team_id=team_id))

    return render_template('player_edit.html', team=dict(t), player=None)


@app.route('/player/<int:player_id>/edit', methods=['GET', 'POST'])
def player_edit(player_id):
    db = get_db()
    p = db.execute('SELECT p.*, t.name team_name, t.color team_color FROM players p JOIN teams t ON p.team_id=t.id WHERE p.id=?', (player_id,)).fetchone()
    if not p:
        flash('Joueur introuvable.', 'error')
        return redirect(url_for('dashboard'))

    t = db.execute('SELECT * FROM teams WHERE id=?', (p['team_id'],)).fetchone()

    if request.method == 'POST':
        name     = request.form.get('name', '').strip()
        number   = request.form.get('number', '').strip()
        position = request.form.get('position', '').strip()
        active   = 1 if request.form.get('active') else 0

        photo_path = p['photo_path']
        new_photo = save_upload(request.files.get('photo'), 'players')
        if new_photo:
            photo_path = new_photo

        db.execute(
            'UPDATE players SET name=?, number=?, position=?, photo_path=?, active=? WHERE id=?',
            (name, number or None, position or None, photo_path, active, player_id)
        )
        db.commit()
        flash(f'Profil de {name} mis à jour.', 'success')
        return redirect(url_for('player', player_id=player_id))

    return render_template('player_edit.html', team=dict(t), player=dict(p))


@app.route('/player/<int:player_id>/delete', methods=['POST'])
def player_delete(player_id):
    db = get_db()
    p = db.execute('SELECT * FROM players WHERE id=?', (player_id,)).fetchone()
    if p:
        team_id = p['team_id']
        db.execute('DELETE FROM at_bats WHERE player_id=?', (player_id,))
        db.execute('DELETE FROM player_stats WHERE player_id=?', (player_id,))
        db.execute('DELETE FROM players WHERE id=?', (player_id,))
        db.commit()
        flash('Joueur supprimé.', 'success')
        return redirect(url_for('team', team_id=team_id))
    return redirect(url_for('dashboard'))


# ---------------------------------------------------------------------------
# Routes — Players
# ---------------------------------------------------------------------------

@app.route('/player/<int:player_id>')
def player(player_id):
    db = get_db()
    p = db.execute('''
        SELECT p.*, t.name team_name, t.abbr team_abbr, t.color team_color, t.id team_id
        FROM players p JOIN teams t ON p.team_id = t.id WHERE p.id=?
    ''', (player_id,)).fetchone()
    if not p:
        flash('Joueur introuvable.', 'error')
        return redirect(url_for('dashboard'))

    career = player_career(player_id)

    match_stats = db.execute('''
        SELECT ps.*, m.date, m.home_score, m.away_score,
               ht.name home_name, at.name away_name,
               ht.abbr home_abbr, at.abbr away_abbr
        FROM player_stats ps
        JOIN matches m ON ps.match_id = m.id
        JOIN teams ht ON m.home_team_id = ht.id
        JOIN teams at ON m.away_team_id = at.id
        WHERE ps.player_id = ?
        ORDER BY m.date DESC
    ''', (player_id,)).fetchall()

    ms_list = []
    for row in match_stats:
        d = dict(row)
        calc_batting(d)
        ms_list.append(d)

    # --- Records personnels (meilleur match) ---
    RECORD_STATS = ['hits', 'hr', 'rbi', 'runs', 'singles', 'doubles', 'triples', 'bb', 'sb']
    records = {s: max((m[s] or 0 for m in ms_list), default=0) for s in RECORD_STATS}
    for m in ms_list:
        m['is_record'] = any((m.get(s) or 0) > 0 and (m.get(s) or 0) >= records[s] for s in ['hits', 'hr', 'rbi'])

    # --- Hot streak (3 et 5 derniers matchs) ---
    def streak_avg(n):
        sub = ms_list[:n]
        ab = sum(m['ab'] or 0 for m in sub)
        h  = sum(m['hits'] or 0 for m in sub)
        return round(h / ab, 3) if ab > 0 else 0.0

    hot = {'last3': streak_avg(3), 'last5': streak_avg(5)}
    career_avg_f = float(career.get('avg', '0') or 0)
    hot['trend3'] = 'hot' if hot['last3'] > career_avg_f + 0.05 else ('cold' if hot['last3'] < career_avg_f - 0.05 else 'neutral')
    hot['trend5'] = 'hot' if hot['last5'] > career_avg_f + 0.05 else ('cold' if hot['last5'] < career_avg_f - 0.05 else 'neutral')

    # --- Données graphique (chronologique) ---
    chart_ms = list(reversed(ms_list))
    chart_data = {
        'labels':   [m['date'] for m in chart_ms],
        'avg':      [round(float(m['avg']), 3) for m in chart_ms],
        'hits':     [m['hits'] or 0 for m in chart_ms],
        'hr':       [m['hr'] or 0 for m in chart_ms],
        'rbi':      [m['rbi'] or 0 for m in chart_ms],
        'career_avg': career_avg_f,
    }

    # --- Saisons disponibles ---
    seasons = [r[0] for r in db.execute(
        "SELECT DISTINCT strftime('%Y', m.date) FROM player_stats ps JOIN matches m ON ps.match_id=m.id WHERE ps.player_id=? ORDER BY 1 DESC",
        (player_id,)
    ).fetchall()]

    all_teams = db.execute('SELECT * FROM teams').fetchall()

    return render_template('player.html', player=dict(p), career=career,
                           match_stats=ms_list, all_teams=all_teams,
                           records=records, hot=hot, chart_data=chart_data, seasons=seasons)


@app.route('/player/<int:player_id>/transfer', methods=['POST'])
def player_transfer(player_id):
    db = get_db()
    new_team = request.form.get('new_team_id')
    if new_team:
        db.execute('UPDATE players SET team_id=? WHERE id=?', (new_team, player_id))
        db.commit()
        flash('Joueur transféré.', 'success')
    return redirect(url_for('player', player_id=player_id))


# ---------------------------------------------------------------------------
# Routes — Matches
# ---------------------------------------------------------------------------

@app.route('/matches')
def matches():
    db = get_db()
    all_matches = db.execute('''
        SELECT m.*, ht.name home_name, ht.abbr home_abbr, ht.color home_color,
                     at.name away_name, at.abbr away_abbr, at.color away_color
        FROM matches m
        JOIN teams ht ON m.home_team_id = ht.id
        JOIN teams at ON m.away_team_id = at.id
        ORDER BY m.date DESC, m.id DESC
    ''').fetchall()
    teams = db.execute('SELECT * FROM teams').fetchall()
    return render_template('matches.html', matches=all_matches, teams=teams)


@app.route('/match/add', methods=['GET', 'POST'])
def match_add():
    db = get_db()
    all_teams = [dict(t) for t in db.execute("SELECT * FROM teams WHERE abbr != 'SUB' ORDER BY id").fetchall()]

    if request.method == 'POST':
        date         = request.form.get('date', '').strip()
        home_team_id = int(request.form.get('home_team_id', 0))
        away_team_id = int(request.form.get('away_team_id', 0))
        innings      = int(request.form.get('innings', 7) or 7)
        notes        = request.form.get('notes', '').strip()

        if not date or not home_team_id or not away_team_id:
            flash('Date et équipes sont obligatoires.', 'error')
            return redirect(url_for('match_add'))

        cursor = db.execute(
            'INSERT INTO matches (date, home_team_id, away_team_id, home_score, away_score, innings, notes) VALUES (?,?,?,?,?,?,?)',
            (date, home_team_id, away_team_id, 0, 0, innings, notes or None)
        )
        match_id = cursor.lastrowid
        _save_at_bats(db, match_id, request.form.get('at_bats_json', '{}'))
        _recompute_match_score(db, match_id)
        db.commit()
        flash('Match ajouté!', 'success')
        return redirect(url_for('match_detail', match_id=match_id))

    home_id   = int(request.args.get('home', all_teams[0]['id'] if all_teams else 0))
    away_id   = int(request.args.get('away', all_teams[1]['id'] if len(all_teams) > 1 else 0))
    home_team = next((t for t in all_teams if t['id'] == home_id), all_teams[0] if all_teams else {})
    away_team = next((t for t in all_teams if t['id'] == away_id), all_teams[-1] if all_teams else {})
    home_players = [dict(p) for p in db.execute('SELECT * FROM players WHERE team_id=? AND active=1 ORDER BY number, name', (home_id,)).fetchall()]
    away_players = [dict(p) for p in db.execute('SELECT * FROM players WHERE team_id=? AND active=1 ORDER BY number, name', (away_id,)).fetchall()]
    sub_players  = [dict(p) for p in db.execute(
        'SELECT p.*, t.name team_name FROM players p JOIN teams t ON p.team_id=t.id '
        'WHERE p.active=1 AND p.team_id NOT IN (?,?) ORDER BY t.name, p.number, p.name',
        (home_id, away_id)
    ).fetchall()]
    today = datetime.now().strftime('%Y-%m-%d')
    return render_template('match_add.html', all_teams=all_teams,
                           home_team=home_team, away_team=away_team,
                           home_players=home_players, away_players=away_players,
                           sub_players=sub_players, today=today)


@app.route('/match/<int:match_id>')
def match_detail(match_id):
    db = get_db()
    m = db.execute('''
        SELECT m.*, ht.name home_name, ht.abbr home_abbr, ht.color home_color, ht.id home_id,
                     at.name away_name, at.abbr away_abbr, at.color away_color, at.id away_id
        FROM matches m
        JOIN teams ht ON m.home_team_id = ht.id
        JOIN teams at ON m.away_team_id = at.id
        WHERE m.id=?
    ''', (match_id,)).fetchone()
    if not m:
        flash('Match introuvable.', 'error')
        return redirect(url_for('matches'))

    def get_team_stats_for_match(team_id):
        # Regular players + subs who played for this team
        rows = db.execute('''
            SELECT ps.*, p.name, p.number, p.position, p.id player_id,
                   p.team_id as player_team_id,
                   t.abbr as player_team_abbr, t.color as player_team_color
            FROM player_stats ps
            JOIN players p ON ps.player_id = p.id
            JOIN teams t ON p.team_id = t.id
            WHERE ps.match_id = ?
              AND (p.team_id = ? OR ps.sub_for_team_id = ?)
            ORDER BY p.team_id = ? DESC, p.number, p.name
        ''', (match_id, team_id, team_id, team_id)).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            calc_batting(d)
            d['is_sub'] = (d['player_team_id'] != team_id)
            result.append(d)
        return result

    home_stats = get_team_stats_for_match(m['home_id'])
    away_stats = get_team_stats_for_match(m['away_id'])

    return render_template('match_detail.html', match=dict(m),
                           home_stats=home_stats, away_stats=away_stats)


@app.route('/match/<int:match_id>/edit', methods=['GET', 'POST'])
def match_edit(match_id):
    db = get_db()
    m = db.execute('''
        SELECT m.*, ht.name home_name, ht.abbr home_abbr, ht.color home_color,
                     at.name away_name, at.abbr away_abbr, at.color away_color
        FROM matches m JOIN teams ht ON m.home_team_id=ht.id JOIN teams at ON m.away_team_id=at.id
        WHERE m.id=?
    ''', (match_id,)).fetchone()
    if not m:
        flash('Match introuvable.', 'error')
        return redirect(url_for('matches'))

    if request.method == 'POST':
        date    = request.form.get('date')
        innings = int(request.form.get('innings', 7) or 7)
        notes   = request.form.get('notes', '')

        db.execute('UPDATE matches SET date=?, innings=?, notes=? WHERE id=?',
                   (date, innings, notes, match_id))

        _save_at_bats(db, match_id, request.form.get('at_bats_json', '{}'))
        _recompute_match_score(db, match_id)

        # Update advanced stats (RBI, runs, SB) entered separately
        for key, val in request.form.items():
            if key.startswith('adv_'):
                parts = key.split('_', 2)
                if len(parts) == 3:
                    _, pid, stat = parts
                    try:
                        pid = int(pid); val = int(val) if val else 0
                    except (ValueError, TypeError):
                        continue
                    if stat in ('rbi', 'runs', 'sb'):
                        db.execute(f'UPDATE player_stats SET {stat}=? WHERE player_id=? AND match_id=?',
                                   (val, pid, match_id))

        db.commit()
        flash('Match mis à jour.', 'success')
        return redirect(url_for('match_detail', match_id=match_id))

    def get_players_with_stats(team_id):
        players = db.execute('SELECT * FROM players WHERE team_id=? AND active=1 ORDER BY number, name', (team_id,)).fetchall()
        result = []
        for p in players:
            ps = db.execute('SELECT * FROM player_stats WHERE player_id=? AND match_id=?', (p['id'], match_id)).fetchone()
            result.append({'player': dict(p), 'stats': dict(ps) if ps else {}})
        return result

    home_players = get_players_with_stats(m['home_team_id'])
    away_players = get_players_with_stats(m['away_team_id'])

    at_bats_data = {}
    for row in db.execute('SELECT player_id, seq, result FROM at_bats WHERE match_id=? ORDER BY player_id, seq', (match_id,)).fetchall():
        pid = str(row['player_id'])
        if pid not in at_bats_data:
            at_bats_data[pid] = []
        while len(at_bats_data[pid]) < row['seq'] - 1:
            at_bats_data[pid].append('')
        at_bats_data[pid].append(row['result'])

    inning_scores = {'home': {}, 'away': {}}
    for row in db.execute('SELECT team_id, inning, runs FROM inning_scores WHERE match_id=?', (match_id,)).fetchall():
        side = 'home' if row['team_id'] == m['home_team_id'] else 'away'
        inning_scores[side][str(row['inning'])] = row['runs']

    return render_template('match_edit.html', match=dict(m),
                           home_players=home_players, away_players=away_players,
                           at_bats_json=json.dumps(at_bats_data),
                           inning_scores_json=json.dumps(inning_scores),
                           innings_count=m['innings'] or 7)


@app.route('/match/<int:match_id>/delete', methods=['POST'])
def match_delete(match_id):
    db = get_db()
    db.execute('DELETE FROM at_bats WHERE match_id=?', (match_id,))
    db.execute('DELETE FROM inning_scores WHERE match_id=?', (match_id,))
    db.execute('DELETE FROM player_stats WHERE match_id=?', (match_id,))
    db.execute('DELETE FROM matches WHERE id=?', (match_id,))
    db.commit()
    flash('Match supprimé.', 'success')
    return redirect(url_for('matches'))


# ---------------------------------------------------------------------------
# Routes — Settings
# ---------------------------------------------------------------------------

@app.route('/settings', methods=['GET', 'POST'])
def settings():
    db = get_db()
    if request.method == 'POST':
        for key in ['league_name', 'season']:
            val = request.form.get(key, '').strip()
            db.execute('INSERT OR REPLACE INTO config (key, value) VALUES (?,?)', (key, val))
        db.commit()
        flash('Paramètres sauvegardés.', 'success')
        return redirect(url_for('settings'))

    cfg = {r['key']: r['value'] for r in db.execute('SELECT * FROM config').fetchall()}
    return render_template('settings.html', cfg=cfg)


# ---------------------------------------------------------------------------
# Routes — Leaderboard
# ---------------------------------------------------------------------------

@app.route('/leaderboard')
def leaderboard():
    db = get_db()
    season = request.args.get('season', '')
    seasons = [r[0] for r in db.execute(
        "SELECT DISTINCT strftime('%Y', date) FROM matches ORDER BY 1 DESC"
    ).fetchall()]
    w = f"AND strftime('%Y', m.date)='{season}'" if season else ''

    rows = db.execute(f'''
        SELECT p.id, p.name, p.photo_path,
               t.name team_name, t.color team_color, t.abbr team_abbr,
               SUM(ps.ab) ab, SUM(ps.singles) singles, SUM(ps.doubles) doubles,
               SUM(ps.triples) triples, SUM(ps.hr) hr, SUM(ps.rbi) rbi,
               SUM(ps.runs) runs, SUM(ps.bb) bb, SUM(ps.so) so, SUM(ps.sb) sb,
               COUNT(DISTINCT ps.match_id) gp
        FROM player_stats ps
        JOIN players p ON ps.player_id = p.id
        JOIN teams t ON p.team_id = t.id
        JOIN matches m ON ps.match_id = m.id
        WHERE t.abbr != 'SUB' {w}
        GROUP BY p.id HAVING ab > 0
    ''').fetchall()

    players = []
    for r in rows:
        d = dict(r)
        calc_batting(d)
        players.append(d)

    return render_template('leaderboard.html', players=players,
                           seasons=seasons, current_season=season)


def _make_csv(headers, rows):
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(headers)
    w.writerows(rows)
    return Response(
        '﻿' + out.getvalue(),  # BOM pour Excel
        mimetype='text/csv; charset=utf-8',
        headers={'Content-Disposition': 'attachment; filename=norballe_stats.csv'}
    )


@app.route('/leaderboard/export.csv')
def leaderboard_csv():
    db = get_db()
    season = request.args.get('season', '')
    w = f"AND strftime('%Y', m.date)='{season}'" if season else ''
    rows = db.execute(f'''
        SELECT p.name, t.name,
               SUM(ps.ab), SUM(ps.singles+ps.doubles+ps.triples+ps.hr),
               SUM(ps.singles), SUM(ps.doubles), SUM(ps.triples), SUM(ps.hr),
               SUM(ps.rbi), SUM(ps.runs), SUM(ps.bb), SUM(ps.so), SUM(ps.sb),
               COUNT(DISTINCT ps.match_id)
        FROM player_stats ps
        JOIN players p ON ps.player_id=p.id
        JOIN teams t ON p.team_id=t.id
        JOIN matches m ON ps.match_id=m.id
        WHERE t.abbr!='SUB' {w}
        GROUP BY p.id HAVING SUM(ps.ab)>0
        ORDER BY (CAST(SUM(ps.singles+ps.doubles+ps.triples+ps.hr) AS REAL)/SUM(ps.ab)) DESC
    ''').fetchall()

    hdrs = ['Joueur','Équipe','AB','H','1B','2B','3B','CC','PP','R','BB','K','BV','MJ']
    data = []
    for r in rows:
        ab, h = r[2] or 0, r[3] or 0
        avg = f'{h/ab:.3f}' if ab > 0 else '.000'
        data.append(list(r) + [avg])
    hdrs.append('MOY')
    return _make_csv(hdrs, data)


@app.route('/team/<int:team_id>/export.csv')
def team_csv(team_id):
    db = get_db()
    t = db.execute('SELECT name FROM teams WHERE id=?', (team_id,)).fetchone()
    rows = db.execute('''
        SELECT p.number, p.name, p.position,
               SUM(ps.ab), SUM(ps.singles+ps.doubles+ps.triples+ps.hr),
               SUM(ps.singles), SUM(ps.doubles), SUM(ps.triples), SUM(ps.hr),
               SUM(ps.rbi), SUM(ps.runs), SUM(ps.bb), SUM(ps.so), SUM(ps.sb),
               COUNT(DISTINCT ps.match_id)
        FROM player_stats ps
        JOIN players p ON ps.player_id=p.id
        WHERE p.team_id=?
        GROUP BY p.id
        ORDER BY p.number, p.name
    ''', (team_id,)).fetchall()

    hdrs = ['#','Joueur','Pos.','AB','H','1B','2B','3B','CC','PP','R','BB','K','BV','MJ','MOY']
    data = []
    for r in rows:
        ab, h = r[3] or 0, r[4] or 0
        avg = f'{h/ab:.3f}' if ab > 0 else '.000'
        data.append(list(r) + [avg])
    return _make_csv(hdrs, data)


# ---------------------------------------------------------------------------
# Routes — Head-to-Head
# ---------------------------------------------------------------------------

@app.route('/head-to-head')
def head_to_head():
    db = get_db()
    teams = db.execute("SELECT * FROM teams WHERE abbr != 'SUB'").fetchall()
    if len(teams) < 2:
        flash('Pas assez d\'équipes.', 'error')
        return redirect(url_for('dashboard'))

    t1, t2 = dict(teams[0]), dict(teams[1])

    matches = db.execute('''
        SELECT m.*,
               CASE WHEN m.home_team_id=:t1 THEN m.home_score ELSE m.away_score END t1_score,
               CASE WHEN m.home_team_id=:t1 THEN m.away_score ELSE m.home_score END t2_score
        FROM matches m
        WHERE (m.home_team_id=:t1 AND m.away_team_id=:t2)
           OR (m.home_team_id=:t2 AND m.away_team_id=:t1)
        ORDER BY m.date DESC
    ''', {'t1': t1['id'], 't2': t2['id']}).fetchall()

    matches = [dict(m) for m in matches]
    t1_wins = sum(1 for m in matches if m['t1_score'] > m['t2_score'])
    t2_wins = sum(1 for m in matches if m['t2_score'] > m['t1_score'])
    ties    = sum(1 for m in matches if m['t1_score'] == m['t2_score'])
    total   = len(matches)
    t1_avg_score = round(sum(m['t1_score'] for m in matches) / total, 1) if total else 0
    t2_avg_score = round(sum(m['t2_score'] for m in matches) / total, 1) if total else 0

    # Top performers en H2H pour chaque équipe
    def h2h_leaders(team_id, stat, limit=5):
        match_ids = [m['id'] for m in matches]
        if not match_ids:
            return []
        placeholders = ','.join('?' * len(match_ids))
        return db.execute(f'''
            SELECT p.id, p.name, SUM(ps.{stat}) val,
                   SUM(ps.ab) ab, SUM(ps.singles+ps.doubles+ps.triples+ps.hr) hits
            FROM player_stats ps
            JOIN players p ON ps.player_id=p.id
            WHERE p.team_id=? AND ps.match_id IN ({placeholders})
            GROUP BY p.id ORDER BY val DESC LIMIT {limit}
        ''', [team_id] + match_ids).fetchall()

    t1_hr  = [dict(r) for r in h2h_leaders(t1['id'], 'hr')]
    t2_hr  = [dict(r) for r in h2h_leaders(t2['id'], 'hr')]
    t1_rbi = [dict(r) for r in h2h_leaders(t1['id'], 'rbi')]
    t2_rbi = [dict(r) for r in h2h_leaders(t2['id'], 'rbi')]

    def add_h2h_avg(rows):
        for r in rows:
            ab = r.get('ab', 0) or 0
            h  = r.get('hits', 0) or 0
            r['avg'] = f'{h/ab:.3f}' if ab > 0 else '.000'
        return rows

    # Scores chart (par match chronologique)
    chart_matches = list(reversed(matches))
    score_chart = {
        'labels': [m['date'] for m in chart_matches],
        't1':     [m['t1_score'] for m in chart_matches],
        't2':     [m['t2_score'] for m in chart_matches],
    }

    return render_template('head_to_head.html',
                           t1=t1, t2=t2, matches=matches,
                           t1_wins=t1_wins, t2_wins=t2_wins, ties=ties, total=total,
                           t1_avg_score=t1_avg_score, t2_avg_score=t2_avg_score,
                           t1_hr=add_h2h_avg(t1_hr), t2_hr=add_h2h_avg(t2_hr),
                           t1_rbi=add_h2h_avg(t1_rbi), t2_rbi=add_h2h_avg(t2_rbi),
                           score_chart=score_chart)


# ---------------------------------------------------------------------------
# Route — Publier sur GitHub Pages
# ---------------------------------------------------------------------------

@app.route('/publier', methods=['GET', 'POST'])
def publier():
    if request.method != 'POST':
        return render_template('publier.html', steps=None)

    import subprocess, sys
    steps  = []
    ok_all = True

    def run(label, cmd):
        nonlocal ok_all
        r = subprocess.run(cmd, capture_output=True, text=True,
                           cwd=BASE_DIR, encoding='utf-8', errors='replace')
        success = r.returncode == 0
        if not success:
            ok_all = False
        steps.append({'label': label, 'ok': success,
                      'out': (r.stdout + r.stderr).strip()})
        return success

    # 1. Générer les pages statiques
    if not run('Génération des pages', [sys.executable, 'freeze.py']):
        return render_template('publier.html', steps=steps, ok=False)

    # 2. Git
    run('git add docs/', ['git', 'add', 'docs/'])
    date_str = datetime.now().strftime('%Y-%m-%d %H:%M')
    commit = run(f'git commit', ['git', 'commit', '-m', f'maj stats {date_str}'])
    # returncode 1 = "nothing to commit" → acceptable
    if not commit and 'nothing to commit' in (steps[-1]['out'] or ''):
        steps[-1]['ok'] = True
    run('git push', ['git', 'push'])

    return render_template('publier.html', steps=steps, ok=ok_all)


# ---------------------------------------------------------------------------
# Routes — Backup / Restore
# ---------------------------------------------------------------------------

@app.route('/backup/download')
def backup_download():
    name = f'norballe_backup_{datetime.now().strftime("%Y%m%d_%H%M%S")}.db'
    return send_from_directory(BASE_DIR, 'norballe.db',
                               as_attachment=True, download_name=name)


@app.route('/backup/restore', methods=['POST'])
def backup_restore():
    f = request.files.get('db_file')
    if not f:
        flash('Aucun fichier fourni.', 'error')
        return redirect(url_for('settings'))
    header = f.read(16)
    f.seek(0)
    if not header.startswith(b'SQLite format 3'):
        flash('Fichier invalide — ce n\'est pas une base SQLite.', 'error')
        return redirect(url_for('settings'))
    # Fermer la connexion active
    close_db()
    dest = os.path.join(BASE_DIR, 'norballe.db')
    shutil.copy(dest, dest + '.bak')
    f.save(dest)
    flash('Base de données restaurée avec succès.', 'success')
    return redirect(url_for('dashboard'))


# ---------------------------------------------------------------------------
# API — Team players (used by JS form)
# ---------------------------------------------------------------------------

@app.route('/api/team_players/<int:team_id>')
def api_team_players(team_id):
    db = get_db()
    players = db.execute(
        'SELECT id, name, number, position FROM players WHERE team_id=? AND active=1 ORDER BY number, name',
        (team_id,)
    ).fetchall()
    return jsonify([dict(p) for p in players])


# ---------------------------------------------------------------------------
# Static file serving for uploads
# ---------------------------------------------------------------------------

@app.route('/uploads/<path:filename>')
def uploaded_file(filename):
    return send_from_directory(UPLOAD_FOLDER, filename)


# ---------------------------------------------------------------------------
# Template filters
# ---------------------------------------------------------------------------

@app.template_filter('format_date')
def format_date(date_str):
    if not date_str:
        return ''
    try:
        return datetime.strptime(str(date_str), '%Y-%m-%d').strftime('%d %b %Y')
    except Exception:
        return date_str


@app.template_filter('stat_or_dash')
def stat_or_dash(val):
    if val is None or val == '':
        return '—'
    return val


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

if __name__ == '__main__':
    os.makedirs(os.path.join(UPLOAD_FOLDER, 'players'), exist_ok=True)
    os.makedirs(os.path.join(UPLOAD_FOLDER, 'matches'), exist_ok=True)
    init_db()
    import webbrowser
    import threading
    def open_browser():
        import time; time.sleep(1.2)
        webbrowser.open('http://localhost:5000')
    threading.Thread(target=open_browser, daemon=True).start()
    print('\n  NORBALLE - Ligue de Balle Molle')
    print('  Serveur demarre : http://localhost:5000')
    print('  Ctrl+C pour arreter\n')
    app.run(debug=False, host='0.0.0.0', port=5000)
