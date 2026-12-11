// HTTPS client for the CardioConnect server.
//
// * Bearer access token (15 min) with automatic one-time refresh on 401.
// * Retries with backoff for GETs and for POSTs that carry an Idempotency-Key
//   (safe to repeat: the server returns the stored response).
// * Network failures become NetworkUnavailable so callers can queue offline.
// * Tokens are kept in memory only; nothing about the session is written to disk.

import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

import 'care_repository.dart';

class ApiException implements Exception {
  ApiException(this.status, this.body);
  final int status;
  final Object? body;

  Map<String, Object?>? get detail {
    final b = body;
    if (b is Map && b['detail'] is Map) return Map<String, Object?>.from(b['detail'] as Map);
    return null;
  }

  String? get code => detail?['code'] as String?;

  List<String> get problems {
    final d = detail;
    if (d == null) {
      final b = body;
      if (b is Map && b['detail'] is String) return [b['detail'] as String];
      return const [];
    }
    if (d['problems'] is List) return (d['problems'] as List).map((e) => '$e').toList();
    if (d['errors'] is List) {
      return (d['errors'] as List).map((e) => '${(e as Map)['loc']}: ${e['msg']}').toList();
    }
    if (d['message'] is String) return [d['message'] as String];
    return [code ?? 'error'];
  }

  @override
  String toString() => 'ApiException($status, ${code ?? body})';
}

String newIdempotencyKey() {
  final r = Random.secure();
  return 'cc-${List.generate(16, (_) => r.nextInt(256).toRadixString(16).padLeft(2, '0')).join()}';
}

/// Only HTTPS is allowed, except the Android emulator/localhost in debug builds.
bool isAllowedServerUrl(String url, {bool debug = false}) {
  final u = Uri.tryParse(url);
  if (u == null || u.host.isEmpty) return false;
  if (u.scheme == 'https') return true;
  const devHosts = {'10.0.2.2', 'localhost', '127.0.0.1'};
  return debug && u.scheme == 'http' && devHosts.contains(u.host);
}

class ApiClient {
  ApiClient(String baseUrl, {http.Client? client, this.timeout = const Duration(seconds: 20)})
      : base = baseUrl.endsWith('/') ? baseUrl.substring(0, baseUrl.length - 1) : baseUrl,
        _http = client ?? http.Client();

  /// e.g. https://cardioconnect.example.org/api/v1
  final String base;
  final http.Client _http;
  final Duration timeout;

  String? _access;
  String? _refresh;
  Completer<bool?>? _refreshing;

  /// Called when the server ends the session (refresh failed).
  void Function()? onSessionExpired;

  /// Test hook to avoid real delays.
  Duration Function(int attempt) backoff = (a) => Duration(milliseconds: 800 * (1 << a));

  bool get hasSession => _access != null;

  void setTokens(String access, String refresh) {
    _access = access;
    _refresh = refresh;
  }

  void clearTokens() {
    _access = null;
    _refresh = null;
  }

  Uri _uri(String path, [Map<String, String>? query]) {
    final u = Uri.parse('$base$path');
    return query == null || query.isEmpty ? u : u.replace(queryParameters: {...u.queryParameters, ...query});
  }

  Map<String, String> _headers({bool json = true, String? idempotencyKey}) => {
        if (json) 'Content-Type': 'application/json',
        'Accept': 'application/json',
        if (_access != null) 'Authorization': 'Bearer $_access',
        if (idempotencyKey != null) 'Idempotency-Key': idempotencyKey,
      };

  Future<Object?> get(String path, {Map<String, String>? query}) =>
      _send('GET', path, query: query, retryable: true);

  Future<Object?> post(String path, Object? body, {String? idempotencyKey, bool auth = true}) =>
      _send('POST', path, body: body, idempotencyKey: idempotencyKey, retryable: idempotencyKey != null, auth: auth);

  Future<Object?> put(String path, Object? body) => _send('PUT', path, body: body, retryable: true);

  Future<Object?> delete(String path) => _send('DELETE', path, retryable: true);

  Future<Uint8List> getBytes(String path) async {
    final res = await _withRetry(() => _http.get(_uri(path), headers: _headers(json: false)).timeout(timeout),
        retryable: true, auth: true, path: path, rebuild: () => _http.get(_uri(path), headers: _headers(json: false)));
    return res.bodyBytes;
  }

  Future<Object?> postMultipart(String path,
      {required Map<String, String> fields,
      required Uint8List bytes,
      required String filename,
      String? idempotencyKey}) async {
    Future<http.Response> build() async {
      final req = http.MultipartRequest('POST', _uri(path))
        ..headers.addAll(_headers(json: false, idempotencyKey: idempotencyKey))
        ..fields.addAll(fields)
        ..files.add(http.MultipartFile.fromBytes('file', bytes, filename: filename));
      return http.Response.fromStream(await _http.send(req).timeout(timeout));
    }

    final res = await _withRetry(build, retryable: idempotencyKey != null, auth: true, path: path, rebuild: build);
    return _decode(res);
  }

  Future<Object?> _send(String method, String path,
      {Object? body,
      Map<String, String>? query,
      String? idempotencyKey,
      bool retryable = false,
      bool auth = true}) async {
    Future<http.Response> build() {
      final uri = _uri(path, query);
      final h = _headers(idempotencyKey: idempotencyKey);
      final payload = body == null ? null : jsonEncode(body);
      switch (method) {
        case 'GET':
          return _http.get(uri, headers: h).timeout(timeout);
        case 'POST':
          return _http.post(uri, headers: h, body: payload).timeout(timeout);
        case 'PUT':
          return _http.put(uri, headers: h, body: payload).timeout(timeout);
        default:
          return _http.delete(uri, headers: h).timeout(timeout);
      }
    }

    final res = await _withRetry(build, retryable: retryable, auth: auth, path: path, rebuild: build);
    return _decode(res);
  }

  Object? _decode(http.Response res) {
    if (res.statusCode == 204 || res.body.isEmpty) return null;
    return jsonDecode(utf8.decode(res.bodyBytes));
  }

  Future<http.Response> _withRetry(Future<http.Response> Function() first,
      {required bool retryable,
      required bool auth,
      required String path,
      required Future<http.Response> Function() rebuild}) async {
    const maxAttempts = 3;
    var refreshed = false;
    for (var attempt = 0;; attempt++) {
      http.Response res;
      try {
        res = await (attempt == 0 ? first() : rebuild());
      } on SocketException catch (e) {
        if (retryable && attempt < maxAttempts - 1) {
          await Future<void>.delayed(backoff(attempt));
          continue;
        }
        throw NetworkUnavailable(e.message);
      } on TimeoutException {
        if (retryable && attempt < maxAttempts - 1) {
          await Future<void>.delayed(backoff(attempt));
          continue;
        }
        throw NetworkUnavailable('timeout');
      } on http.ClientException catch (e) {
        if (retryable && attempt < maxAttempts - 1) {
          await Future<void>.delayed(backoff(attempt));
          continue;
        }
        throw NetworkUnavailable(e.message);
      }
      if (res.statusCode == 401 && auth && !refreshed && _refresh != null && !path.startsWith('/auth/')) {
        refreshed = true;
        final ok = await _refreshTokens();
        if (ok == null) throw NetworkUnavailable('refresh failed: offline');
        if (ok) {
          attempt--; // the retry after a refresh does not count as a network attempt
          continue;
        }
        onSessionExpired?.call();
        throw SessionExpired();
      }
      if (retryable && attempt < maxAttempts - 1 && const {429, 502, 503, 504}.contains(res.statusCode)) {
        await Future<void>.delayed(backoff(attempt));
        continue;
      }
      if (res.statusCode >= 400) {
        Object? body;
        try {
          body = jsonDecode(utf8.decode(res.bodyBytes));
        } catch (_) {
          body = null;
        }
        throw ApiException(res.statusCode, body);
      }
      return res;
    }
  }

  /// true: new tokens; false: the server rejected the refresh token (session over);
  /// null: the server could not be reached (keep the session, treat as offline).
  Future<bool?> _refreshTokens() async {
    final inflight = _refreshing;
    if (inflight != null) return inflight.future;
    final c = Completer<bool?>();
    _refreshing = c;
    try {
      final res = await _http
          .post(_uri('/auth/refresh'),
              headers: {'Content-Type': 'application/json'}, body: jsonEncode({'refresh_token': _refresh}))
          .timeout(timeout);
      if (res.statusCode == 200) {
        final j = jsonDecode(utf8.decode(res.bodyBytes)) as Map<String, dynamic>;
        setTokens(j['access_token'] as String, j['refresh_token'] as String);
        c.complete(true);
      } else if (res.statusCode >= 500) {
        c.complete(null);
      } else {
        clearTokens();
        c.complete(false);
      }
    } catch (_) {
      c.complete(null);
    } finally {
      _refreshing = null;
    }
    return c.future;
  }
}
