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
'''
