// Offline outbox: submissions made without network are kept on the phone (in
// Keystore-backed secure storage, per user) and sent later with the SAME
// Idempotency-Key, so a retry can never create a duplicate on the server.

import 'dart:convert';

import '../data/db_open.dart' show secureStorage;

abstract class KeyValueStore {
  Future<String?> read(String key);
  Future<void> write(String key, String value);
  Future<void> delete(String key);
}

class SecureKeyValueStore implements KeyValueStore {
  @override
  Future<String?> read(String key) => secureStorage.read(key: key);
  @override
  Future<void> write(String key, String value) => secureStorage.write(key: key, value: value);
  @override
  Future<void> delete(String key) => secureStorage.delete(key: key);
}

class MemoryKeyValueStore implements KeyValueStore {
  final Map<String, String> data = {};
  @override
  Future<String?> read(String key) async => data[key];
  @override
  Future<void> write(String key, String value) async => data[key] = value;
  @override
  Future<void> delete(String key) async => data.remove(key);
}

class OutboxEntry {
  OutboxEntry({
    required this.id,
    required this.kind,
    required this.path,
    required this.body,
    required this.idempotencyKey,
    required this.createdAt,
    this.attachmentPath,
    this.attachmentFields,
    this.attempts = 0,
    this.lastError,
    this.failed = false,
  });

  final String id;
  final String kind; // inr | vital | symptoms | message | dose | document
  final String path;
  final Map<String, Object?> body;
  final String idempotencyKey;
  final DateTime createdAt;
  final String? attachmentPath; // local file to upload first
  final Map<String, String>? attachmentFields;
  int attempts;
  String? lastError;
  bool failed; // rejected by the server; kept for the user to see, not retried

  Map<String, Object?> toJson() => {
        'id': id,
        'kind': kind,
        'path': path,
        'body': body,
        'key': idempotencyKey,
        'created': createdAt.toUtc().toIso8601String(),
        'attachment': attachmentPath,
        'fields': attachmentFields,
        'attempts': attempts,
        'error': lastError,
        'failed': failed,
      };

  factory OutboxEntry.fromJson(Map<String, Object?> j) => OutboxEntry(
        id: j['id'] as String,
        kind: j['kind'] as String,
        path: j['path'] as String,
        body: Map<String, Object?>.from(j['body'] as Map),
        idempotencyKey: j['key'] as String,
        createdAt: DateTime.parse(j['created'] as String),
        attachmentPath: j['attachment'] as String?,
        attachmentFields: j['fields'] == null ? null : Map<String, String>.from(j['fields'] as Map),
        attempts: (j['attempts'] as num?)?.toInt() ?? 0,
        lastError: j['error'] as String?,
        failed: j['failed'] == true,
      );
}

class Outbox {
  Outbox(this.store, this.userId);
  final KeyValueStore store;
  final int userId;

  String get _key => 'cc_outbox_u$userId';

  Future<List<OutboxEntry>> load() async {
    final raw = await store.read(_key);
    if (raw == null || raw.isEmpty) return [];
    try {
      return (jsonDecode(raw) as List).map((e) => OutboxEntry.fromJson(Map<String, Object?>.from(e as Map))).toList();
    } catch (_) {
      return [];
    }
  }

  Future<void> save(List<OutboxEntry> entries) async {
    if (entries.isEmpty) {
      await store.delete(_key);
    } else {
      await store.write(_key, jsonEncode(entries.map((e) => e.toJson()).toList()));
    }
  }

  Future<void> add(OutboxEntry e) async {
    final all = await load();
    all.add(e);
    await save(all);
  }

  Future<int> pendingCount() async => (await load()).where((e) => !e.failed).length;

  Future<int> rejectedCount() async => (await load()).where((e) => e.failed).length;

  Future<void> removeRejected() async => save((await load()).where((e) => !e.failed).toList());
}
