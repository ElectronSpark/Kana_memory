package org.example.kanamemory;

import android.annotation.TargetApi;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.os.Looper;
import android.speech.RecognitionSupport;
import android.speech.RecognitionSupportCallback;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;

import java.util.function.Consumer;
import java.util.function.Supplier;

/** Explicit opt-in only. Android's recognizer is queried without supplying audio. */
public final class AndroidJapanese {
    private AndroidJapanese() { }

    /** Worker-thread capability query only. This does not prove external PCM support. */
    public static boolean installed(Context context) throws InterruptedException {
        if (context == null || Build.VERSION.SDK_INT < 33
                || Looper.myLooper() == Looper.getMainLooper()) return false;
        try {
            return Api33.create(context.getApplicationContext(), null).installed();
        } catch (RuntimeException ignored) {
            return false;
        }
    }

    /**
     * Supply a new inert PCM-only session per call. No such provider ships by default.
     * RecognizerIntent.EXTRA_AUDIO_SOURCE may be ignored in favor of the mic.
     * Never substitute SpeechRecognizer.startListening for a reviewed PCM session.
     */
    public static KanaSpeaking.OfflineDecoder adapt(
            Context context, Supplier<JapaneseDecoder.PcmSession> reviewedProvider) {
        if (context == null || reviewedProvider == null || Build.VERSION.SDK_INT < 33) return null;
        try {
            return Api33.create(context.getApplicationContext(), reviewedProvider);
        } catch (RuntimeException ignored) {
            return null;
        }
    }

    @TargetApi(33)
    private static final class Api33 implements JapaneseDecoder.Probe {
        private final Context context;
        private SpeechRecognizer service;

        private Api33(Context context) {
            this.context = context;
        }

        static JapaneseDecoder create(Context context, Supplier<JapaneseDecoder.PcmSession> provider) {
            return new JapaneseDecoder(context.getMainExecutor(), () -> new Api33(context),
                                       provider, 1000, 3500);
        }

        @Override public void check(Consumer<Boolean> done) {
            if (!SpeechRecognizer.isOnDeviceRecognitionAvailable(context)) {
                done.accept(false);
                return;
            }
            service = SpeechRecognizer.createOnDeviceSpeechRecognizer(context);
            Intent intent = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                    .putExtra(RecognizerIntent.EXTRA_LANGUAGE, "ja-JP")
                    .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL,
                              RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
            service.checkRecognitionSupport(intent, context.getMainExecutor(),
                    new RecognitionSupportCallback() {
                        @Override public void onSupportResult(RecognitionSupport support) {
                            try {
                                done.accept(support != null && JapaneseDecoder.japaneseInstalled(
                                        support.getInstalledOnDeviceLanguages(),
                                        support.getOnlineLanguages()));
                            } catch (RuntimeException ignored) {
                                done.accept(false);
                            }
                        }

                        @Override public void onError(int error) {
                            done.accept(false);
                        }
                    });
        }

        @Override public void destroy() {
            SpeechRecognizer old = service;
            service = null;
            if (old != null) old.destroy();
        }
    }
}
