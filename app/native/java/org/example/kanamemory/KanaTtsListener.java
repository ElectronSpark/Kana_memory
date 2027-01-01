package org.example.kanamemory;

import android.speech.tts.UtteranceProgressListener;
import android.speech.tts.Voice;
import java.util.Locale;
import java.util.Set;
import org.json.JSONArray;

/** Android speech callbacks and bulk access to the installed voice descriptors. */
public final class KanaTtsListener extends UtteranceProgressListener {
    // The caller keeps the very same array. Its order links each profile
    // to the engine's Voice object, even for repeated locale/quality pairs.
    public static String describeVoices(Object[] voices) {
        JSONArray rows = new JSONArray();
        for (Object entry : voices) {
            Voice voice = (Voice) entry;
            Locale locale = voice.getLocale();
            Set<String> features = voice.getFeatures();
            rows.put(new JSONArray()
                    .put(voice.getName()).put(locale.getLanguage()).put(locale.getCountry())
                    .put(locale.toLanguageTag()).put(voice.getQuality())
                    .put(voice.isNetworkConnectionRequired())
                    .put(features != null && features.contains("notInstalled")));
        }
        return rows.toString();
    }

    public static Voice findVoice(Set<Voice> voices, String name) {
        for (Voice voice : voices) {
            if (name.equals(voice.getName())) return voice;
        }
        return null;
    }

    public interface Events {
        void onStart(String utteranceId);
        void onDone(String utteranceId);
        void onError(String utteranceId, int errorCode);
        void onStop(String utteranceId, boolean interrupted);
    }

    private final Events events;

    public KanaTtsListener(Events events) { this.events = events; }
    @Override public void onStart(String id) { events.onStart(id); }
    @Override public void onDone(String id) { events.onDone(id); }
    @Override public void onError(String id) { events.onError(id, -1); }
    @Override public void onError(String id, int code) { events.onError(id, code); }
    @Override public void onStop(String id, boolean interrupted) { events.onStop(id, interrupted); }
}
