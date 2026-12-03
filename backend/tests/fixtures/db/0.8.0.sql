BEGIN TRANSACTION;
CREATE TABLE "admin" (
	id INTEGER NOT NULL, 
	password_hash VARCHAR NOT NULL, 
	totp_secret VARCHAR NOT NULL, 
	last_totp_step INTEGER NOT NULL, 
	passkey_user_id VARCHAR NOT NULL, 
	CONSTRAINT pk_admin PRIMARY KEY (id)
);
INSERT INTO "admin" VALUES(1,'$argon2id$v=19$m=19456,t=2,p=1$8dQB7LM1QbRQNuUgMj6XnA$gsjUz1pd4i5p5WdYtxrzDCCtBRbUWgV2AJgHfUASh1M','JBSWY3DPEHPK3PXP',59000000,'MDEyMzQ1Njc4OWFiY2RlZg');
CREATE TABLE alembic_version (
	version_num VARCHAR(32) NOT NULL, 
	CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);
INSERT INTO "alembic_version" VALUES('0004');
CREATE TABLE container (
	id INTEGER NOT NULL, 
	host_id INTEGER NOT NULL, 
	name VARCHAR NOT NULL, 
	docker_id VARCHAR, 
	compose_project VARCHAR, 
	image VARCHAR, 
	tag VARCHAR, 
	enabled BOOLEAN NOT NULL, 
	release_source VARCHAR, 
	source_confirmed BOOLEAN NOT NULL, 
	CONSTRAINT pk_container PRIMARY KEY (id), 
	CONSTRAINT fk_container_host_id_host FOREIGN KEY(host_id) REFERENCES host (id) ON DELETE CASCADE, 
	CONSTRAINT uq_container_host_id_name UNIQUE (host_id, name)
);
INSERT INTO "container" VALUES(1,1,'app','aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa','demo','example/app','1.0.0',1,'example/app',1);
INSERT INTO "container" VALUES(2,1,'db','bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb','demo','example/db','latest',1,NULL,0);
INSERT INTO "container" VALUES(3,1,'excluded',NULL,NULL,'example/off','2',0,NULL,0);
CREATE TABLE container_sample (
	container_id INTEGER NOT NULL, 
	tier VARCHAR(3) NOT NULL, 
	time DATETIME NOT NULL, 
	cpu_percent FLOAT, 
	mem_used INTEGER NOT NULL, 
	mem_limit INTEGER NOT NULL, 
	net_rx_bps FLOAT, 
	net_tx_bps FLOAT, 
	disk_read_bps FLOAT, 
	disk_write_bps FLOAT, 
	CONSTRAINT pk_container_sample PRIMARY KEY (container_id, tier, time), 
	CONSTRAINT fk_container_sample_container_id_container FOREIGN KEY(container_id) REFERENCES container (id) ON DELETE CASCADE
);
INSERT INTO "container_sample" VALUES(1,'1m','2026-11-20 11:59:00.000000',1.5,67108864,8589934592,100.0,50.0,0.0,512.0);
INSERT INTO "container_sample" VALUES(2,'1m','2026-11-20 11:59:00.000000',1.5,67108864,8589934592,100.0,50.0,0.0,512.0);
INSERT INTO "container_sample" VALUES(3,'1m','2026-11-20 11:59:00.000000',1.5,67108864,8589934592,100.0,50.0,0.0,512.0);
INSERT INTO "container_sample" VALUES(1,'1m','2026-11-20 11:58:00.000000',NULL,67108864,8589934592,NULL,NULL,NULL,NULL);
INSERT INTO "container_sample" VALUES(2,'1m','2026-11-20 11:58:00.000000',NULL,67108864,8589934592,NULL,NULL,NULL,NULL);
INSERT INTO "container_sample" VALUES(3,'1m','2026-11-20 11:58:00.000000',NULL,67108864,8589934592,NULL,NULL,NULL,NULL);
INSERT INTO "container_sample" VALUES(1,'15m','2026-11-20 11:45:00.000000',1.5,67108864,8589934592,100.0,50.0,0.0,512.0);
INSERT INTO "container_sample" VALUES(2,'15m','2026-11-20 11:45:00.000000',1.5,67108864,8589934592,100.0,50.0,0.0,512.0);
INSERT INTO "container_sample" VALUES(3,'15m','2026-11-20 11:45:00.000000',1.5,67108864,8589934592,100.0,50.0,0.0,512.0);
INSERT INTO "container_sample" VALUES(1,'15m','2026-11-20 11:30:00.000000',NULL,67108864,8589934592,NULL,NULL,NULL,NULL);
INSERT INTO "container_sample" VALUES(2,'15m','2026-11-20 11:30:00.000000',NULL,67108864,8589934592,NULL,NULL,NULL,NULL);
INSERT INTO "container_sample" VALUES(3,'15m','2026-11-20 11:30:00.000000',NULL,67108864,8589934592,NULL,NULL,NULL,NULL);
INSERT INTO "container_sample" VALUES(1,'1h','2026-11-20 11:00:00.000000',1.5,67108864,8589934592,100.0,50.0,0.0,512.0);
INSERT INTO "container_sample" VALUES(2,'1h','2026-11-20 11:00:00.000000',1.5,67108864,8589934592,100.0,50.0,0.0,512.0);
INSERT INTO "container_sample" VALUES(3,'1h','2026-11-20 11:00:00.000000',1.5,67108864,8589934592,100.0,50.0,0.0,512.0);
INSERT INTO "container_sample" VALUES(1,'1h','2026-11-20 10:00:00.000000',NULL,67108864,8589934592,NULL,NULL,NULL,NULL);
INSERT INTO "container_sample" VALUES(2,'1h','2026-11-20 10:00:00.000000',NULL,67108864,8589934592,NULL,NULL,NULL,NULL);
INSERT INTO "container_sample" VALUES(3,'1h','2026-11-20 10:00:00.000000',NULL,67108864,8589934592,NULL,NULL,NULL,NULL);
CREATE TABLE event (
	id INTEGER NOT NULL, 
	container_id INTEGER NOT NULL, 
	kind VARCHAR(16) NOT NULL, 
	time DATETIME NOT NULL, 
	CONSTRAINT pk_event PRIMARY KEY (id), 
	CONSTRAINT fk_event_container_id_container FOREIGN KEY(container_id) REFERENCES container (id) ON DELETE CASCADE
);
INSERT INTO "event" VALUES(1,1,'became_unhealthy','2026-01-01 12:00:00.000000');
INSERT INTO "event" VALUES(2,1,'recovered_health','2026-01-01 12:05:00.000000');
CREATE TABLE host (
	id INTEGER NOT NULL, 
	name VARCHAR NOT NULL, 
	CONSTRAINT pk_host PRIMARY KEY (id)
);
INSERT INTO "host" VALUES(1,'local');
CREATE TABLE passkey (
	id INTEGER NOT NULL, 
	credential_id VARCHAR NOT NULL, 
	public_key VARCHAR NOT NULL, 
	sign_count INTEGER NOT NULL, 
	rp_id VARCHAR NOT NULL, 
	transports JSON NOT NULL, 
	backed_up BOOLEAN NOT NULL, 
	label VARCHAR NOT NULL, 
	created DATETIME NOT NULL, 
	last_used DATETIME, 
	CONSTRAINT pk_passkey PRIMARY KEY (id), 
	CONSTRAINT uq_passkey_credential_id UNIQUE (credential_id)
);
INSERT INTO "passkey" VALUES(1,'dGVzdC1jcmVkLTE','cHVibGljLWtleS0x',0,'wt.example.com','["internal", "hybrid"]',1,'Pixel Fixture','2026-12-02 12:00:00.000000',NULL);
CREATE TABLE push_subscription (
	id INTEGER NOT NULL, 
	endpoint_hash VARCHAR NOT NULL, 
	endpoint VARCHAR NOT NULL, 
	p256dh VARCHAR NOT NULL, 
	auth VARCHAR NOT NULL, 
	label VARCHAR NOT NULL, 
	created DATETIME NOT NULL, 
	CONSTRAINT pk_push_subscription PRIMARY KEY (id), 
	CONSTRAINT uq_push_subscription_endpoint_hash UNIQUE (endpoint_hash)
);
INSERT INTO "push_subscription" VALUES(1,'0000000000000000000000000000000000000000000000000000000000000000','https://fcm.googleapis.com/fcm/send/fake-fixture-token','BHzyexiNA09-ilI4AwS1GsPAiWnid_IbNaYLSPxHZpl4B3dVENuO0EApPZrGn3Qw27p9reY86YIpngS3nSJ4c9E','MDAwMDAwMDAwMDAwMDAwMA','Pixel Fixture','2026-12-01 12:00:00.000000');
CREATE TABLE repo_cache (
	repo VARCHAR NOT NULL, 
	etag VARCHAR, 
	latest_tag VARCHAR, 
	releases JSON NOT NULL, 
	fetched_at DATETIME, 
	error VARCHAR, 
	CONSTRAINT pk_repo_cache PRIMARY KEY (repo)
);
INSERT INTO "repo_cache" VALUES('example/app','W/"fake-etag"','v1.1.0','[{"tag": "v1.1.0", "notes": "Fix CVE-2026-0001.", "draft": false, "prerelease": false}, {"tag": "v1.0.1", "notes": "Small fixes.", "draft": false, "prerelease": false}]','2026-01-01 12:00:00.000000',NULL);
INSERT INTO "repo_cache" VALUES('example/broken',NULL,NULL,'[]','2026-01-01 12:00:00.000000','HTTP 404');
CREATE TABLE session (
	token_hash VARCHAR NOT NULL, 
	created DATETIME NOT NULL, 
	expires DATETIME NOT NULL, 
	last_seen DATETIME NOT NULL, 
	CONSTRAINT pk_session PRIMARY KEY (token_hash)
);
INSERT INTO "session" VALUES('1f6c5885dd7c9cc60b10d325f516118329bb9bef047515ddf049302c47f2b13e','2026-01-01 12:00:00.000000','2026-01-31 12:00:00.000000','2026-01-01 12:00:00.000000');
CREATE TABLE setting (
	"key" VARCHAR NOT NULL, 
	value JSON NOT NULL, 
	CONSTRAINT pk_setting PRIMARY KEY ("key")
);
INSERT INTO "setting" VALUES('check_interval_hours',12);
INSERT INTO "setting" VALUES('restart_count',4);
INSERT INTO "setting" VALUES('restart_window_minutes',15);
INSERT INTO "setting" VALUES('llm_url','"http://llm.example.test:11434"');
INSERT INTO "setting" VALUES('llm_model','"fake-model"');
INSERT INTO "setting" VALUES('metrics_interval_seconds',10);
INSERT INTO "setting" VALUES('vapid','{"public_key": "BGsX0fLhLEJH-Lzm5WOkQPJ3A32BLeszoPShOUXYmMKWT-NC4v4af5uO5-tKfA-eFivOM1drMV7Oy7ZAaDe_UfU", "private_key": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAE"}');
CREATE TABLE "update" (
	id INTEGER NOT NULL, 
	container_id INTEGER NOT NULL, 
	from_version VARCHAR NOT NULL, 
	to_version VARCHAR NOT NULL, 
	severity VARCHAR(8) NOT NULL, 
	summary VARCHAR NOT NULL, 
	release_notes VARCHAR NOT NULL, 
	notified_at DATETIME, 
	CONSTRAINT pk_update PRIMARY KEY (id), 
	CONSTRAINT fk_update_container_id_container FOREIGN KEY(container_id) REFERENCES container (id) ON DELETE CASCADE, 
	CONSTRAINT uq_update_container_id_to_version UNIQUE (container_id, to_version)
);
INSERT INTO "update" VALUES(1,1,'1.0.0','1.1.0','critical','This update fixes a security problem.','Fix CVE-2026-0001.

Small fixes.','2026-01-01 12:00:00.000000');
CREATE TABLE vm_sample (
	host_id INTEGER NOT NULL, 
	tier VARCHAR(3) NOT NULL, 
	time DATETIME NOT NULL, 
	cpu_percent FLOAT, 
	mem_used INTEGER NOT NULL, 
	mem_total INTEGER NOT NULL, 
	swap_used INTEGER NOT NULL, 
	swap_total INTEGER NOT NULL, 
	load_1 FLOAT NOT NULL, 
	load_5 FLOAT NOT NULL, 
	load_15 FLOAT NOT NULL, 
	disk_used INTEGER NOT NULL, 
	disk_total INTEGER NOT NULL, 
	disk_read_bps FLOAT, 
	disk_write_bps FLOAT, 
	net_rx_bps FLOAT, 
	net_tx_bps FLOAT, 
	CONSTRAINT pk_vm_sample PRIMARY KEY (host_id, tier, time), 
	CONSTRAINT fk_vm_sample_host_id_host FOREIGN KEY(host_id) REFERENCES host (id) ON DELETE CASCADE
);
INSERT INTO "vm_sample" VALUES(1,'1m','2026-11-20 11:59:00.000000',12.5,3221225472,8589934592,0,4294967296,0.5,0.4,0.3,42949672960,107374182400,1024.0,2048.0,300.0,100.0);
INSERT INTO "vm_sample" VALUES(1,'1m','2026-11-20 11:58:00.000000',NULL,3221225472,8589934592,0,4294967296,0.5,0.4,0.3,42949672960,107374182400,NULL,NULL,NULL,NULL);
INSERT INTO "vm_sample" VALUES(1,'15m','2026-11-20 11:45:00.000000',12.5,3221225472,8589934592,0,4294967296,0.5,0.4,0.3,42949672960,107374182400,1024.0,2048.0,300.0,100.0);
INSERT INTO "vm_sample" VALUES(1,'15m','2026-11-20 11:30:00.000000',NULL,3221225472,8589934592,0,4294967296,0.5,0.4,0.3,42949672960,107374182400,NULL,NULL,NULL,NULL);
INSERT INTO "vm_sample" VALUES(1,'1h','2026-11-20 11:00:00.000000',12.5,3221225472,8589934592,0,4294967296,0.5,0.4,0.3,42949672960,107374182400,1024.0,2048.0,300.0,100.0);
INSERT INTO "vm_sample" VALUES(1,'1h','2026-11-20 10:00:00.000000',NULL,3221225472,8589934592,0,4294967296,0.5,0.4,0.3,42949672960,107374182400,NULL,NULL,NULL,NULL);
CREATE INDEX ix_event_container_id ON event (container_id);
CREATE INDEX ix_update_container_id ON "update" (container_id);
CREATE INDEX ix_container_sample_tier_time ON container_sample (tier, time);
COMMIT;
