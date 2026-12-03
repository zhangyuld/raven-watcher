"""Personal package snapshots preserve data while validating paths and destination credentials."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import zipfile
from app.infrastructure.portable_data import snapshot, stage, stage_modules, DATABASE


class PortableDataTests(unittest.TestCase):
    """Use synthetic private data only; no actual user profile or model credentials."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name); self.source = self.root/'source'; self.source.mkdir()
        self.target = self.root/'target'; self.target.mkdir()
        self.db = sqlite3.connect(self.source/DATABASE)
        self.db.executescript('PRAGMA journal_mode=WAL; PRAGMA user_version=20; CREATE TABLE documents(id TEXT PRIMARY KEY,value TEXT); CREATE TABLE knowledge_libraries(id TEXT,directory TEXT);')
        for name,value in {'settings':{'theme':'dark','prompt':str(self.source)},'credentials':{'default':'old-cipher'},'credential_backups':{'default':['older']},'cognition_diagnostics':{'raw':'private-error'}}.items(): self.db.execute('INSERT INTO documents VALUES (?,?)',(name,json.dumps(value)))
        self.db.execute('INSERT INTO knowledge_libraries VALUES (?,?)',('user',str(self.source/'knowledge/user'))); self.db.commit()
        (self.source/'knowledge/user/子目录').mkdir(parents=True)
        (self.source/'knowledge/user/子目录/资料.md').write_text('私有资料',encoding='utf-8')
        (self.source/'Local State').write_text('not-for-package')
        (self.source/'credential.bin').write_text('not-for-package')
        (self.source/'logs').mkdir();(self.source/'logs/error.log').write_text('not-for-package')
        self.archive = self.root/'snapshot.zip'

    def tearDown(self):
        self.db.close(); self.temp.cleanup()

    def test_live_wal_snapshot_and_rekeyed_stage(self):
        result=snapshot(self.source,self.archive)
        self.assertEqual(result['credentials'],{'default':'old-cipher'})
        with zipfile.ZipFile(self.archive) as archive:
            self.assertNotIn('Local State',archive.namelist()); self.assertNotIn('credential.bin',archive.namelist())
            self.assertFalse(any(name.startswith('logs/') for name in archive.namelist()))
        destination=self.target/'.migration-stage-test'
        stage(self.archive,destination,{'default':'destination-cipher'},self.target)
        with closing(sqlite3.connect(destination/DATABASE)) as db:
            documents={key:json.loads(value) for key,value in db.execute('SELECT * FROM documents')}
            self.assertEqual(documents['credentials'],{'default':'destination-cipher'})
            self.assertNotIn('credential_backups',documents);self.assertNotIn('cognition_diagnostics',documents)
            self.assertEqual(documents['settings']['theme'],'dark')
            self.assertEqual(documents['settings']['prompt'],str(self.source))
            self.assertEqual(db.execute('SELECT directory FROM knowledge_libraries').fetchone()[0],str(self.target/'knowledge/user'))
        db.close()
        self.assertEqual((destination/'knowledge/user/子目录/资料.md').read_text(encoding='utf-8'),'私有资料')
        self.assertEqual(json.loads(self.db.execute("SELECT value FROM documents WHERE id='credentials'").fetchone()[0]),{'default':'old-cipher'})

    def test_modified_hash_and_traversal_are_rejected_before_install(self):
        snapshot(self.source,self.archive)
        for malicious in ('../outside','knowledge/../outside','knowledge/./ambiguous'):
            value={'schema':1,'entries':{DATABASE:{'size':1,'sha256':'bad'},malicious:{'size':1,'sha256':'bad'}}}
            bad=self.root/'bad.zip'
            with zipfile.ZipFile(bad,'w') as archive:
                archive.writestr('manifest.json',json.dumps(value));archive.writestr(DATABASE,b'x');archive.writestr(malicious,b'x')
            with self.assertRaises(ValueError): stage(bad,self.target/'.migration-stage-bad',{},self.target)
            self.assertFalse((self.root/'outside').exists());self.assertFalse((self.target/DATABASE).exists())

    def test_newer_schema_and_non_application_database_are_rejected(self):
        self.db.execute('PRAGMA user_version=21');self.db.commit()
        with self.assertRaises(ValueError): snapshot(self.source,self.archive)

    def test_snapshot_excludes_os_key_ciphertext_from_database(self):
        snapshot(self.source,self.archive)
        with zipfile.ZipFile(self.archive) as archive:
            manifest=json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['entries'][DATABASE]['sha256'],hashlib.sha256(archive.read(DATABASE)).hexdigest())
            raw=archive.read(DATABASE)
            self.assertNotIn(b'old-cipher',raw)

    def test_selected_modules_keep_local_credentials_chat_and_unselected_files(self):
        self.db.executescript("CREATE VIRTUAL TABLE knowledge_fts USING fts5(chunk_id UNINDEXED, terms); INSERT INTO knowledge_fts(rowid,chunk_id,terms) VALUES(5,'source-chunk','synthetic text');")
        snapshot(self.source, self.archive)
        incoming = self.root/'incoming'
        stage(self.archive, incoming, {'default': 'incoming-key'}, self.target)
        with closing(sqlite3.connect(self.target/DATABASE)) as db, db:
            db.executescript("""
                CREATE TABLE documents(id TEXT PRIMARY KEY,value TEXT);
                CREATE TABLE knowledge_libraries(id TEXT,directory TEXT);
                CREATE VIRTUAL TABLE knowledge_fts USING fts5(chunk_id UNINDEXED, terms);
                CREATE TABLE conversations(id TEXT PRIMARY KEY);
                INSERT INTO documents VALUES('credentials','target-key'),('settings','target-settings'),('skills','target-skills');
                INSERT INTO conversations VALUES('local-chat');
                INSERT INTO knowledge_fts VALUES('old-chunk','old text');
            """)
        (self.target/'attachments').mkdir()
        (self.target/'attachments'/'local.txt').write_text('local attachment')
        output = self.root/'replacement'
        self.assertEqual(stage_modules(incoming, self.target, output, ['knowledge']), {'directories': ['knowledge']})
        with closing(sqlite3.connect(output/DATABASE)) as db:
            self.assertEqual(dict(db.execute('SELECT * FROM documents')), {'credentials': 'target-key', 'settings': 'target-settings', 'skills': 'target-skills'})
            self.assertEqual(db.execute('SELECT id FROM conversations').fetchall(), [('local-chat',)])
            self.assertEqual(db.execute("SELECT rowid,chunk_id FROM knowledge_fts WHERE knowledge_fts MATCH 'synthetic'").fetchall(), [(5, 'source-chunk')])
            self.assertEqual(db.execute('SELECT directory FROM knowledge_libraries').fetchone()[0], str(self.target/'knowledge/user'))
        self.assertTrue((output/'knowledge').is_dir())
        self.assertEqual((self.target/'attachments'/'local.txt').read_text(), 'local attachment')

    def test_chat_and_cognition_restore_together_with_message_references(self):
        schema = """
            CREATE TABLE messages(id TEXT PRIMARY KEY);
            CREATE TABLE message_extractions(id TEXT PRIMARY KEY, message_id TEXT REFERENCES messages(id));
        """
        self.db.executescript(schema + "INSERT INTO messages(rowid,id) VALUES(41,'source'); INSERT INTO message_extractions VALUES('fact','source');")
        with closing(sqlite3.connect(self.target/DATABASE)) as db, db:
            db.executescript('CREATE TABLE documents(id TEXT PRIMARY KEY,value TEXT);' + schema)
            db.executescript("INSERT INTO messages VALUES('local'); INSERT INTO message_extractions VALUES('old-fact','local');")
        with self.assertRaisesRegex(ValueError, '必须一并恢复'):
            stage_modules(self.source, self.target, self.root/'rejected', ['chat'])
        output = self.root/'replacement'
        stage_modules(self.source, self.target, output, ['chat', 'memory'])
        with closing(sqlite3.connect(output/DATABASE)) as db:
            self.assertEqual(db.execute('SELECT rowid,id FROM messages').fetchall(), [(41, 'source')])
            self.assertEqual(db.execute('SELECT id,message_id FROM message_extractions').fetchall(), [('fact', 'source')])
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])


class ThemeTests(unittest.TestCase):
    """Display-only writes preserve connections and unrelated preference drafts."""

    def test_theme_save_default_validation_and_restart(self):
        import sys
        from fastapi.testclient import TestClient
        from app.main import create_app
        with tempfile.TemporaryDirectory() as folder:
            root=Path(__file__).resolve().parents[2]
            app=create_app(Path(folder),'token',root,sys.executable)
            with TestClient(app) as client:
                self.assertEqual(client.put('/settings/theme',json={'theme':'dark'}).status_code,401)
                client.headers['Authorization']='Bearer token'
                before=client.get('/settings').json();self.assertEqual(before['theme'],'light')
                response=client.put('/settings/theme',json={'theme':'dark'});self.assertEqual(response.status_code,200)
                self.assertEqual(response.json()['connections'],before['connections'])
                self.assertEqual(client.put('/settings/theme',json={'theme':'invalid'}).status_code,422)
                client.put('/settings',json={'normalize_input':False,'tools_enabled':False,'welcome_message':'保留主题'})
                self.assertEqual(client.get('/settings').json()['theme'],'dark')
            app=create_app(Path(folder),'new',root,sys.executable)
            with TestClient(app) as client:
                client.headers['Authorization']='Bearer new'
                self.assertEqual(client.get('/settings').json()['theme'],'dark')
