// ApiRepository against a scripted fake server (package:http MockClient).
// Synthetic data only.

import 'dart:convert';

import 'package:cardioconnect/data/api_client.dart';
import 'package:cardioconnect/data/api_repository.dart';
import 'package:cardioconnect/data/care_repository.dart';
import 'package:cardioconnect/data/outbox.dart';
import 'package:cardioconnect/domain/inr_engine.dart';
import 'package:cardioconnect/domain/models.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

const _base = 'https://cc.test/api/v1';

Map<String, Object?> _loginBody({String access = 'a1', String refresh = 'r1'}) => {
      'access_token': access,
      'refresh_token': refresh,
      'token_type': 'bearer',
      'user': {
        'id': 7,
        'role': 'patient',
        'login_id': '9000000001',
        'display_name': 'Synthetic Patient',
        'pin_hash': '',
        'salt': '',
        'patient_id': 3,
        'failed_attempts': 0,
        'locked_until': null,
        'is_active': true,
      },
      'context': {
        'patient_ids': [3]
      },
    };

http.Response _json(int status, Object body) =>
    http.Response(jsonEncode(body), status, headers: {'content-type': 'application/json'});

class _Server {
  final requests = <http.Request>[];
  http.Response Function(http.Request r)? handler;
  bool offline = false;

  MockClient get client => MockClient((r) async {
        requests.add(r);
        if (offline) throw http.ClientException('offline');
        return handler!(r);
      });
}

void main() {
  late _Server server;
  late ApiClient api;
  late ApiRepository repo;
  late MemoryKeyValueStore store;

  setUp(() {
    server = _Server();
    api = ApiClient(_base, client: server.client)..backoff = (_) => Duration.zero;
    store = MemoryKeyValueStore();
    repo = ApiRepository(api, store: store, clock: () => DateTime(2026, 12, 1, 10));
  });

  group('login mapping', () {
    test('success starts a session with the patient context', () async {
      server.handler = (r) => r.url.path.endsWith('/auth/login') ? _json(200, _loginBody()) : _json(200, []);
      final res = await repo.login(UserRole.patient, '9000000001', '482615');
      expect(res.error, isNull);
      expect(res.session!.patientId, 3);
      expect(api.hasSession, isTrue);
      final body = jsonDecode(server.requests.first.body) as Map;
      expect(body['identifier'], '9000000001');
      expect(server.requests.first.headers['Authorization'], isNull);
    });

    test('wrong PIN reports remaining attempts', () async {
      server.handler = (_) => _json(401, {
            'detail': {'code': 'unknown_or_wrong', 'remaining': 3}
          });
      final res = await repo.login(UserRole.patient, '9000000001', '000000');
      expect(res.error, LoginError.wrongPin);
      expect(res.remainingAttempts, 3);
    });

    test('TOTP, not-activated, locked and offline are distinguished', () async {
      server.handler = (_) => _json(401, {
            'detail': {'code': 'totp_required'}
          });
      expect((await repo.login(UserRole.clinician, 'DR1', 'x')).error, LoginError.totpRequired);
      server.handler = (_) => _json(403, {
            'detail': {'code': 'not_activated'}
          });
      expect((await repo.login(UserRole.patient, 'p', 'x')).error, LoginError.notActivated);
      server.handler = (_) => _json(423, {
            'detail': {'code': 'locked', 'locked_until': '2026-12-01T10:15:00Z'}
          });
      expect((await repo.login(UserRole.patient, 'p', 'x')).error, LoginError.locked);
      server.offline = true;
      expect((await repo.login(UserRole.patient, 'p', 'x')).error, LoginError.network);
    });
  });

  test('expired access token is refreshed once and the request retried', () async {
    var calls = 0;
    server.handler = (r) {
      final p = r.url.path;
      if (p.endsWith('/auth/login')) return _json(200, _loginBody());
      if (p.endsWith('/auth/refresh')) return _json(200, {'access_token': 'a2', 'refresh_token': 'r2'});
      if (p.endsWith('/outbox-noop')) return _json(200, {});
      calls++;
      if (r.headers['Authorization'] == 'Bearer a1') {
        return _json(401, {
          'detail': {'code': 'expired'}
        });
      }
      return _json(200, {'ok': true});
    };
    await repo.login(UserRole.patient, '9000000001', '482615');
    final res = await api.get('/patients/3/anything');
    expect(res, {'ok': true});
    expect(calls, 2);
    expect(server.requests.where((r) => r.url.path.endsWith('/auth/refresh')).length, 1);
  });

  test('refused refresh ends the session', () async {
    var expired = false;
    api.onSessionExpired = () => expired = true;
    server.handler = (r) {
      final p = r.url.path;
      if (p.endsWith('/auth/login')) return _json(200, _loginBody());
      if (p.endsWith('/auth/refresh')) {
        return _json(401, {
          'detail': {'code': 'invalid_refresh'}
        });
      }
      return _json(401, {
        'detail': {'code': 'expired'}
      });
    };
    await repo.login(UserRole.patient, '9000000001', '482615');
    await expectLater(api.get('/patients/3/x'), throwsA(isA<SessionExpired>()));
    expect(expired, isTrue);
  });

  test('consent and access errors map to the existing exceptions', () async {
    server.handler = (r) {
      if (r.url.path.endsWith('/auth/login')) return _json(200, _loginBody());
      if (r.url.path.contains('/symptom')) {
        return _json(403, {
          'detail': {'code': 'consent_required', 'message': 'Core-care consent is not active'}
        });
      }
      return _json(404, {'detail': 'Not found'});
    };
    final s = (await repo.login(UserRole.patient, '9000000001', '482615')).session!;
    await expectLater(repo.getPatient(s, 99), throwsA(isA<AccessDenied>()));
    await expectLater(repo.listSymptomReports(s, 3), throwsA(isA<ConsentRequired>()));
  });

  test('offline INR submission is queued and later sent once with the same Idempotency-Key', () async {
    server.handler = (r) => r.url.path.endsWith('/auth/login') ? _json(200, _loginBody()) : _json(200, []);
    final s = (await repo.login(UserRole.patient, '9000000001', '482615')).session!;

    server.offline = true;
    final out = await repo.submitInr(s, 3, rawValue: '2.6', sampleDate: DateTime(2026, 12, 1));
    expect(out.queuedOffline, isTrue);
    // No plan cached on this phone: the app must not claim a classification.
    expect(out.evaluation!.classification, InrClassification.noApprovedPlan);
    expect(await repo.pendingSubmissions(), 1);
    final attemptedKeys = server.requests
        .where((r) => r.url.path.endsWith('/inr-results'))
        .map((r) => r.headers['Idempotency-Key'])
        .toSet();
    expect(attemptedKeys.length, 1);

    server.offline = false;
    final posted = <http.Request>[];
    server.handler = (r) {
      if (r.url.path.endsWith('/inr-results')) {
        posted.add(r);
        return _json(201, {'id': 1});
      }
      return _json(200, []);
    };
    expect(await repo.flushOutbox(), 1);
    expect(await repo.pendingSubmissions(), 0);
    expect(posted.length, 1);
    expect(posted.single.headers['Idempotency-Key'], attemptedKeys.single);
    expect((jsonDecode(posted.single.body) as Map)['value'], '2.6');
    expect(await repo.flushOutbox(), 0);
  });

  test('a queued item rejected by the server is kept and marked, not retried forever', () async {
    server.handler = (r) => r.url.path.endsWith('/auth/login') ? _json(200, _loginBody()) : _json(200, []);
    final s = (await repo.login(UserRole.patient, '9000000001', '482615')).session!;
    server.offline = true;
    await repo.submitInr(s, 3, rawValue: '2.6', sampleDate: DateTime(2026, 12, 1));
    server.offline = false;
    server.handler = (_) => _json(409, {
          'detail': {'code': 'duplicate'}
        });
    final before = server.requests.length;
    expect(await repo.flushOutbox(), 0);
    expect(server.requests.length, before + 1); // sent once and rejected
    expect(await repo.flushOutbox(), 0);
    expect(server.requests.length, before + 1); // not sent again
    expect(await repo.pendingSubmissions(), 0); // rejected items no longer count as pending...
    expect(await repo.rejectedSubmissions(), 1); // ...but are kept so the patient is told
    final box = await Outbox(store, 7).load();
    expect(box.single.failed, isTrue);
    await repo.discardRejected();
    expect(await repo.rejectedSubmissions(), 0);
  });

  test('only https server addresses are accepted outside debug builds', () {
    expect(isAllowedServerUrl('https://cc.example.org/api/v1'), isTrue);
    expect(isAllowedServerUrl('http://cc.example.org/api/v1'), isFalse);
    expect(isAllowedServerUrl('http://10.0.2.2:8000/api/v1'), isFalse);
    expect(isAllowedServerUrl('http://10.0.2.2:8000/api/v1', debug: true), isTrue);
  });
}
