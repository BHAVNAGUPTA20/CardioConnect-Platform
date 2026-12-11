import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'app.dart';
import 'core/app_state.dart';
import 'core/i18n.dart';
import 'services/notification_service.dart';
import 'ui/common/widgets.dart' show cleanupViewerCache;

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await SystemChrome.setPreferredOrientations([DeviceOrientation.portraitUp]);
  await I18n.load();
  // Backend (clinic server or on-device demo) is chosen at first run and
  // remembered; see BackendChoiceScreen and core/server_config.dart.
  cleanupViewerCache().ignore();
  final state = AppState();
  await state.init();
  try {
    await NotificationService.instance.init();
  } catch (_) {
    // Reminders are optional; the app must still work without them.
  }
  runApp(CardioConnectApp(state: state));
}
