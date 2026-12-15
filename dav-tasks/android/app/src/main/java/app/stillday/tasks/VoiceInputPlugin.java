package app.stillday.tasks;

import android.Manifest;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;

import com.getcapacitor.JSObject;
import com.getcapacitor.PermissionState;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;

/** One-shot speech recognition; all recognizer state and callbacks are confined to the main thread. */
@CapacitorPlugin(name = "VoiceInput", permissions = @Permission(alias = "microphone", strings = Manifest.permission.RECORD_AUDIO))
public class VoiceInputPlugin extends Plugin {
    private final Handler main = new Handler(Looper.getMainLooper());
    private PluginCall active;
    private SpeechRecognizer recognizer;
    private final Runnable timeout = () -> fail("No speech was detected in time. Try again.");
    private boolean destroyed;

    @PluginMethod public void listen(PluginCall call) {
        main.post(() -> {
            if (destroyed || active != null) {
                call.reject("Voice input is busy. Try again.");
                return;
            }
            if (!SpeechRecognizer.isRecognitionAvailable(getContext())) {
                call.reject("No speech recognition service is available on this phone.");
                return;
            }
            active = call;
            if (getPermissionState("microphone") == PermissionState.GRANTED) start(call);
            else requestPermissionForAlias("microphone", call, "permissionResult");
        });
    }

    @PermissionCallback private void permissionResult(PluginCall call) {
        main.post(() -> {
            if (call != active) return;
            if (getPermissionState("microphone") == PermissionState.GRANTED) start(call);
            else fail("Allow microphone access in Android settings to use voice input.");
        });
    }

    private void start(PluginCall session) {
        try {
            recognizer = SpeechRecognizer.createSpeechRecognizer(getContext());
            recognizer.setRecognitionListener(new RecognitionListener() {
                @Override public void onReadyForSpeech(Bundle params) {}
                @Override public void onBeginningOfSpeech() {}
                @Override public void onRmsChanged(float rmsdB) {}
                @Override public void onBufferReceived(byte[] buffer) {}
                @Override public void onEndOfSpeech() {}
                @Override public void onPartialResults(Bundle partialResults) {}
                @Override public void onEvent(int eventType, Bundle params) {}

                @Override public void onResults(Bundle results) {
                    if (session != active) return;
                    var texts = results.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                    if (texts != null) {
                        for (String text : texts) {
                            if (text != null && !text.trim().isEmpty()) {
                                finish(text.trim(), null);
                                return;
                            }
                        }
                    }
                    fail("No speech could be recognized. Try again.");
                }

                @Override public void onError(int error) {
                    if (session != active) return;
                    fail(switch (error) {
                        case SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "No speech could be recognized. Try again.";
                        case SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "Allow microphone access to use voice input.";
                        case SpeechRecognizer.ERROR_NETWORK, SpeechRecognizer.ERROR_NETWORK_TIMEOUT, SpeechRecognizer.ERROR_SERVER -> "The speech service couldn’t connect. Check your connection and try again.";
                        case SpeechRecognizer.ERROR_AUDIO -> "Couldn’t access the microphone. Try again.";
                        case SpeechRecognizer.ERROR_RECOGNIZER_BUSY -> "The speech service is busy. Try again.";
                        case SpeechRecognizer.ERROR_LANGUAGE_NOT_SUPPORTED, SpeechRecognizer.ERROR_LANGUAGE_UNAVAILABLE -> "The speech service doesn’t support the current language or needs a language download.";
                        default -> "Voice input couldn’t finish. Try again.";
                    });
                }
            });
            Intent request = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                .putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1);
            main.postDelayed(timeout, 25_000);
            recognizer.startListening(request);
        } catch (RuntimeException e) {
            fail("Couldn’t start Android speech recognition. Try again.");
        }
    }

    @PluginMethod public void cancel(PluginCall call) {
        main.post(() -> {
            finish(null, null);
            call.resolve();
        });
    }

    @Override protected void handleOnPause() {
        // Don’t interrupt a pending microphone permission prompt, only active microphone use.
        if (recognizer != null) finish(null, null);
    }

    @Override protected void handleOnDestroy() {
        destroyed = true;
        finish(null, null);
    }

    private void fail(String message) { finish(null, message); }

    private void finish(String text, String error) {
        PluginCall call = active;
        active = null;
        main.removeCallbacks(timeout);
        if (recognizer != null) {
            recognizer.cancel();
            recognizer.destroy();
            recognizer = null;
        }
        if (call == null) return;
        if (error != null) call.reject(error);
        else call.resolve(new JSObject().put("cancelled", text == null).put("text", text == null ? "" : text));
    }
}
