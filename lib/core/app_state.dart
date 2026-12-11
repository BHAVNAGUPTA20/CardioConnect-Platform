// Global app state: backend, session, language, text size, inactivity timeout,
// offline outbox status.

import 'dart:async';

import 'package:flutter/foundation.dart' show kDebugMode;
import 'package:flutter/widgets.dart';

import '../data/api_client.dart';
import '../data/api_repository.dart';
import '../data/db_open.dart' show openAppDatabase, secureStorage;
import '../data/repository.dart';
import '../data/seed.dart' show isDatabaseEmpty;
import '../domain/models.dart';
import 'i18n.dart';
import 'server_config.dart';

const Duration kPatientIdleTimeout = Duration(minutes: 15);
const Duration kClinicianIdleTimeout = Duration(minutes: 5);

class AppState extends ChangeNotifier with WidgetsBindingObserver {
  AppState();

  CareRepository? _repo;
  BackendMode _mode = BackendMode.unset;
  String _apiUrl = '';

  Session? _session;
  AppLanguage _language = AppLanguage.en;
  double _textScale = 1.0;
  bool _onboarded = false;
  bool _dbEmpty = false;
  DateTime _lastActivity = DateTime.now();
  Timer? _idleTimer;
  Timer? _syncTimer;
  bool _timedOut = false;
  int _pending = 0;

  /// The active backend. Only read after [hasBackend] is true.
  CareRepository get repo => _repo!;
  bool get hasBackend => _repo != null;
  BackendMode get mode => _mode;
  String get apiUrl => _apiUrl;
  bool get isServerMode => _mode == BackendMode.server;

  Session? get session => _session;
  AppLanguage get language => _language;
  double get textScale => _textScale;
  bool get onboarded => _onboarded;
  bool get dbEmpty => _dbEmpty;
  int get pendingSubmissions => _pending;
  int get rejectedSubmissions => _rejected;
  int _rejected = 0;
  bool get consumeTimedOut {
    final v = _timedOut;
    _timedOut = false;
    return v;
  }

  Strings get t => I18n.of(_language);

  Future<void> init() async {
    _language = AppLanguage.fromCode(await secureStorage.read(key: 'pref_lang'));
    _textScale = double.tryParse(await secureStorage.read(key: 'pref_scale') ?? '') ?? 1.0;
    _onboarded = (await secureStorage.read(key: 'pref_onboarded')) == 'true';
    final cfg = await ServerConfig.load();
    if (cfg.mode != BackendMode.unset) {
      await useBackend(cfg.mode, apiUrl: cfg.apiUrl, persist: false);
    }
    WidgetsBinding.instance.addObserver(this);
    _idleTimer = Timer.periodic(const Duration(seconds: 20), (_) => _checkIdle());
    _syncTimer = Timer.periodic(const Duration(seconds: 60), (_) => syncNow());
  }

  /// Select the clinic server (production) or the on-device demo database.
  Future<void> useBackend(BackendMode mode, {String apiUrl = '', bool persist = true}) async {
    if (mode == BackendMode.server) {
      if (!isAllowedServerUrl(apiUrl, debug: kDebugMode)) {
        throw ArgumentError('The server address must start with https://');
      }
      final client = ApiClient(apiUrl);
      client.onSessionExpired = () => signOut(timedOut: true);
      _repo = ApiRepository(client);
      _dbEmpty = false;
    } else if (mode == BackendMode.demo) {
      final repo = Repository(await openAppDatabase());
      _repo = repo;
      _dbEmpty = await isDatabaseEmpty(repo);
    }
    _mode = mode;
    _apiUrl = apiUrl;
    if (persist) await ServerConfig.save(mode, apiUrl: apiUrl);
    notifyListeners();
  }

  void setDbEmpty(bool v) {
    _dbEmpty = v;
    notifyListeners();
  }

  Future<void> setLanguage(AppLanguage l, {bool persistToPatient = true}) async {
    _language = l;
    await secureStorage.write(key: 'pref_lang', value: l.code);
    final s = _session;
    if (persistToPatient && s != null && s.patientId != null) {
      await repo.setLanguage(s, s.patientId!, l);
    }
    notifyListeners();
  }

  Future<void> setTextScale(double v) async {
    _textScale = v;
    await secureStorage.write(key: 'pref_scale', value: v.toString());
    notifyListeners();
  }

  Future<void> completeOnboarding() async {
    _onboarded = true;
    await secureStorage.write(key: 'pref_onboarded', value: 'true');
    notifyListeners();
  }

  Future<void> signIn(Session s) async {
    _session = s;
    _lastActivity = DateTime.now();
    if (s.patientId != null) {
      try {
        final p = await repo.getPatient(s, s.patientId!);
        _language = p.language;
        await secureStorage.write(key: 'pref_lang', value: p.language.code);
      } catch (_) {
        // Offline at sign-in: keep the device language.
      }
    }
    await refreshPending();
    notifyListeners();
  }

  Future<void> signOut({bool timedOut = false}) async {
    final s = _session;
    _session = null;
    _timedOut = timedOut;
    _pending = 0;
    _rejected = 0;
    if (s != null) await repo.logout(s);
    notifyListeners();
  }

  Future<void> refreshPending() async {
    if (!hasBackend || _session == null) return;
    final n = await repo.pendingSubmissions();
    final r = await repo.rejectedSubmissions();
    if (n != _pending || r != _rejected) {
      _pending = n;
      _rejected = r;
      notifyListeners();
    }
  }

  /// Send queued offline submissions (if any) and refresh the counter.
  Future<int> syncNow() async {
    if (!hasBackend || _session == null || !repo.isRemote) return 0;
    final sent = await repo.flushOutbox();
    await refreshPending();
    return sent;
  }

  Future<void> discardRejected() async {
    await repo.discardRejected();
    await refreshPending();
  }

  void touch() => _lastActivity = DateTime.now();

  /// Rebuild dependants after data changes (e.g. clinician edits).
  void refresh() => notifyListeners();

  Duration get _timeout =>
      (_session?.role == UserRole.clinician || _session?.role == UserRole.admin)
          ? kClinicianIdleTimeout
          : kPatientIdleTimeout;

  void _checkIdle() {
    if (_session == null) return;
    if (DateTime.now().difference(_lastActivity) > _timeout) {
      signOut(timedOut: true);
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      _checkIdle();
      syncNow();
    }
  }

  @override
  void dispose() {
    _idleTimer?.cancel();
    _syncTimer?.cancel();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }
}

class AppScope extends InheritedNotifier<AppState> {
  const AppScope({super.key, required AppState state, required super.child})
      : super(notifier: state);

  static AppState of(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<AppScope>()!.notifier!;

  /// Read without subscribing to rebuilds.
  static AppState read(BuildContext context) =>
      context.getInheritedWidgetOfExactType<AppScope>()!.notifier!;
}
