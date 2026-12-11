// Which backend the app uses: the clinic server (production) or the on-device
// demo database. Stored in secure storage; a build can preset the server with
//   flutter build apk --dart-define=CC_API_URL=https://cardioconnect.example.org/api/v1

import '../data/db_open.dart' show secureStorage;

enum BackendMode { unset, server, demo }

class ServerConfig {
  ServerConfig(this.mode, this.apiUrl);
  final BackendMode mode;
  final String apiUrl;

  static const String buildTimeUrl = String.fromEnvironment('CC_API_URL');

  static Future<ServerConfig> load() async {
    final m = await secureStorage.read(key: 'cc_backend_mode');
    final url = await secureStorage.read(key: 'cc_api_url') ?? buildTimeUrl;
    final mode = switch (m) {
      'server' => BackendMode.server,
      'demo' => BackendMode.demo,
      _ => buildTimeUrl.isNotEmpty ? BackendMode.server : BackendMode.unset,
    };
    return ServerConfig(mode, url);
  }

  static Future<void> save(BackendMode mode, {String? apiUrl}) async {
    await secureStorage.write(key: 'cc_backend_mode', value: mode.name);
    if (apiUrl != null) await secureStorage.write(key: 'cc_api_url', value: apiUrl);
  }
}
