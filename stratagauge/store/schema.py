DDL = '''
CREATE TABLE IF NOT EXISTS layer (
    id TEXT PRIMARY KEY, blocks INTEGER NOT NULL, parent TEXT REFERENCES layer(id),
    installed TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS layer_mark (
    owner TEXT NOT NULL REFERENCES layer(id), lba INTEGER NOT NULL,
    kind TEXT NOT NULL, data BLOB, PRIMARY KEY (owner, lba)
);
CREATE TABLE IF NOT EXISTS draft (
    id TEXT PRIMARY KEY, label TEXT NOT NULL, blocks INTEGER NOT NULL,
    parent TEXT REFERENCES layer(id), revision INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'open', sealed TEXT REFERENCES layer(id)
);
CREATE TABLE IF NOT EXISTS draft_mark (
    owner TEXT NOT NULL REFERENCES draft(id), lba INTEGER NOT NULL,
    kind TEXT NOT NULL, data BLOB, PRIMARY KEY (owner, lba)
);
CREATE TABLE IF NOT EXISTS merge_session (
    id TEXT PRIMARY KEY, label TEXT NOT NULL, blocks INTEGER NOT NULL,
    base TEXT NOT NULL REFERENCES layer(id),
    left_tip TEXT NOT NULL REFERENCES layer(id), right_tip TEXT NOT NULL REFERENCES layer(id),
    left_branch TEXT NOT NULL, right_branch TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'open', sealed TEXT REFERENCES layer(id),
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS merge_decision (
    session TEXT NOT NULL REFERENCES merge_session(id), lba INTEGER NOT NULL,
    touched_left INTEGER NOT NULL, touched_right INTEGER NOT NULL,
    conflict INTEGER NOT NULL, decided_side TEXT, kind TEXT, source TEXT,
    PRIMARY KEY (session, lba)
);
'''
