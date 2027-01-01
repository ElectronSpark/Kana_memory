package org.example.kanamemory;

import android.Manifest;
import android.content.Context;
import android.content.pm.PackageManager;
import android.media.AudioAttributes;
import android.media.AudioDeviceInfo;
import android.media.AudioFocusRequest;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioRecord;
import android.media.AudioRouting;
import android.media.AudioTrack;
import android.media.MediaRecorder;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;

import androidx.activity.ComponentActivity;
import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.lifecycle.Lifecycle;
import androidx.lifecycle.LifecycleEventObserver;
import androidx.lifecycle.LifecycleOwner;

import java.nio.ShortBuffer;
import java.util.UUID;

/** UI-thread bridge for a single opted-in page. Launching permission never starts capture. */
public final class KanaSpeaking implements LifecycleEventObserver {
    public interface Events {
        void permission(int token, boolean granted);
        void captured(int token, boolean valid, boolean silent);
        void replayed(int token, boolean success);
        void recognized(int token, String text, boolean ambiguous);
        void interrupted();
        void visibility(boolean resumed);
    }

    /** Trusted local adapter only. Never retain input, persist data or use network.
     * Return null when unavailable. Stop promptly on Thread interruption. */
    public interface OfflineDecoder {
        Hypothesis decode(ShortBuffer samples, int sampleRate) throws Exception;
    }

    public static final class Hypothesis {
        public final String text;
        public final boolean ambiguous;

        public Hypothesis(String text, boolean ambiguous) {
            this.text = text;
            this.ambiguous = ambiguous;
        }
    }

    private final Handler main = new Handler(Looper.getMainLooper());
    private final ComponentActivity activity;
    private final AudioManager audio;
    private final Events events;
    private final OfflineDecoder decoder;
    private ActivityResultLauncher<String> permission;
    private AudioRecord recorder;
    private AudioTrack track;
    private AudioFocusRequest focus;
    private AudioRouting.OnRoutingChangedListener route;
    private SpeakingClip clip;
    private Thread decoding;
    private boolean closed;
    private int captureToken;
    private int generation;
    private final Object inputLock = new Object();

    public KanaSpeaking(ComponentActivity activity, Events events, OfflineDecoder decoder) {
        this.activity = activity;
        this.events = events;
        this.decoder = decoder;
        this.audio = (AudioManager) activity.getSystemService(Context.AUDIO_SERVICE);
        activity.getLifecycle().addObserver(this);
    }

    private boolean active() {
        return !closed && activity.getLifecycle().getCurrentState() == Lifecycle.State.RESUMED;
    }

    public boolean permitted() {
        return active() && activity.checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                == PackageManager.PERMISSION_GRANTED;
    }

    public void request(int token) {
        if (!active() || permission != null || clip != null) throw new IllegalStateException();
        int id = ++generation;
        permission = activity.getActivityResultRegistry().register("speak-" + UUID.randomUUID(),
                new ActivityResultContracts.RequestPermission(), granted -> {
                    if (generation != id || closed) return;
                    unregister();
                    events.permission(token, granted);
                });
        permission.launch(Manifest.permission.RECORD_AUDIO);
    }

    private void unregister() {
        ActivityResultLauncher<String> launcher = permission;
        permission = null;
        if (launcher != null) launcher.unregister();
    }

    private static AudioAttributes attributes() {
        return new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build();
    }

    private void acquire(int id) {
        focus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_EXCLUSIVE)
                .setAudioAttributes(attributes()).setWillPauseWhenDucked(true)
                .setOnAudioFocusChangeListener(change -> {
                    if (id == generation && change < 0) interrupt();
                }, main).build();
        if (audio.requestAudioFocus(focus) != AudioManager.AUDIOFOCUS_REQUEST_GRANTED)
            throw new IllegalStateException();
    }

    private void releaseFocus() {
        AudioFocusRequest old = focus;
        focus = null;
        if (old != null) audio.abandonAudioFocusRequest(old);
    }

    private void watchRoute(AudioRouting device, int id) {
        // A transition from "not routed yet" to the initial route is normal.
        AudioDeviceInfo initial = device.getRoutedDevice();
        final int[] first = {initial == null ? -1 : initial.getId()};
        route = changed -> {
            if (generation != id) return;
            AudioDeviceInfo now = changed.getRoutedDevice();
            int next = now == null ? -1 : now.getId();
            if (first[0] != -1 && first[0] != next) interrupt();
            else first[0] = next;
        };
        device.addOnRoutingChangedListener(route, main);
    }

    public void capture(int token, int seconds) {
        if (!permitted() || clip != null || permission != null || track != null)
            throw new IllegalStateException();
        int id = ++generation;
        captureToken = token;
        try {
            acquire(id);
            clip = new SpeakingClip(seconds);
            int minimum = AudioRecord.getMinBufferSize(SpeakingClip.RATE,
                    AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
            if (minimum <= 0) throw new IllegalStateException();
            recorder = new AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION,
                    SpeakingClip.RATE, AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT, Math.max(minimum, SpeakingClip.CHUNK * 8));
            if (recorder.getState() != AudioRecord.STATE_INITIALIZED)
                throw new IllegalStateException();
            recorder.startRecording();
            if (recorder.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING)
                throw new IllegalStateException();
            watchRoute(recorder, id);
            long end = SystemClock.elapsedRealtime() + seconds * 1000L;
            AudioRecord source = recorder;
            new Thread(() -> read(source, token, end), "KanaCapture").start();
        } catch (RuntimeException failure) {
            reset();
            throw failure;
        }
    }

    private void read(AudioRecord source, int token, long end) {
        SpeakingClip.Reader reader = (pcm, start, size) ->
                source.read(pcm, start, size, AudioRecord.READ_NON_BLOCKING);
        try {
            while (SystemClock.elapsedRealtime() < end) {
                int n;
                synchronized (inputLock) {
                    if (recorder != source) return;
                    n = clip.read(reader);
                    if (clip.full()) break;
                }
                if (n == 0) SystemClock.sleep(8);
            }
            // Hard stop even when the application event loop stalls.
            synchronized (inputLock) {
                if (recorder != source) return;
                source.stop();
            }
            main.post(() -> { if (recorder == source) finish(token); });
        } catch (RuntimeException failure) {
            synchronized (inputLock) {
                if (recorder == source) {
                    try { source.stop(); } catch (RuntimeException ignored) { source.release(); }
                }
            }
            main.post(() -> {
                if (recorder == source) {
                    reset();
                    events.captured(token, false, false);
                }
            });
        }
    }

    public void finish(int token) {
        if (recorder == null || captureToken != token) return;
        generation++;
        boolean ok;
        try {
            stopInput();
            releaseFocus();
            ok = permitted();
        } catch (RuntimeException failure) {
            ok = false;
        }
        if (!ok) {
            reset();
            events.captured(token, false, false);
            return;
        }
        boolean signal = clip.seal();
        events.captured(token, signal, !signal);
    }

    private void stopInput() {
        synchronized (inputLock) {
            AudioRecord old = recorder;
            recorder = null;
            if (old == null) return;
            try {
                if (route != null) old.removeOnRoutingChangedListener(route);
                if (old.getRecordingState() == AudioRecord.RECORDSTATE_RECORDING) old.stop();
            } finally {
                old.release();
            }
        }
    }

    public void recognize(int token) {
        if (!active() || clip == null || decoding != null || recorder != null || track != null)
            throw new IllegalStateException();
        if (decoder == null) {
            events.recognized(token, null, false);
            return;
        }
        ShortBuffer input = clip.input();
        int id = ++generation;
        decoding = new Thread(() -> {
            Hypothesis answer = null;
            try {
                answer = decoder.decode(input, SpeakingClip.RATE);
            } catch (Exception ignored) {
                // No decoder text or exception data in diagnostic logs.
            }
            Hypothesis result = answer;
            main.post(() -> {
                if (id != generation || !active()) return;
                decoding = null;
                events.recognized(token, result == null ? null : result.text,
                                  result != null && result.ambiguous);
            });
        }, "KanaLocalDecode");
        decoding.start();
    }

    public void abortRecognition() {
        if (decoding != null) {
            generation++;
            decoding.interrupt();
            decoding = null;
        }
    }

    public void replay(int token) {
        if (!active() || clip == null || recorder != null || track != null || decoding != null)
            throw new IllegalStateException();
        int id = ++generation;
        try {
            acquire(id);
            int frames = clip.input().remaining();
            track = new AudioTrack.Builder().setAudioAttributes(attributes())
                    .setAudioFormat(new AudioFormat.Builder().setSampleRate(SpeakingClip.RATE)
                            .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                            .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build())
                    .setTransferMode(AudioTrack.MODE_STATIC).setBufferSizeInBytes(frames * 2)
                    .build();
            clip.play(track::write);
            track.play();
            watchRoute(track, id);
            long until = SystemClock.elapsedRealtime() + 2000L + frames * 1000L / SpeakingClip.RATE;
            main.postDelayed(new Runnable() {
                @Override public void run() {
                    if (id != generation || track == null) return;
                    boolean done;
                    try {
                        done = track.getPlaybackHeadPosition() >= frames;
                    } catch (RuntimeException failure) {
                        interrupt();
                        return;
                    }
                    if (!done && SystemClock.elapsedRealtime() < until) {
                        main.postDelayed(this, 25);
                        return;
                    }
                    generation++;
                    try {
                        stopOutput();
                        releaseFocus();
                    } catch (RuntimeException failure) {
                        interrupt();
                        return;
                    }
                    events.replayed(token, done);
                }
            }, 25);
        } catch (RuntimeException failure) {
            generation++;
            try { stopOutput(); } finally { releaseFocus(); }
            throw failure;
        }
    }

    private void stopOutput() {
        AudioTrack old = track;
        track = null;
        if (old == null) return;
        try {
            if (route != null) old.removeOnRoutingChangedListener(route);
            if (old.getPlayState() == AudioTrack.PLAYSTATE_PLAYING) old.stop();
        } finally {
            old.release();
        }
    }

    private void interrupt() {
        reset();
        events.interrupted();
    }

    public void reset() {
        generation++;
        abortRecognition();
        try { stopInput(); } catch (RuntimeException ignored) { }
        try { stopOutput(); } catch (RuntimeException ignored) { }
        if (clip != null) clip.erase();
        clip = null;
        route = null;
        try { releaseFocus(); } catch (RuntimeException ignored) { }
        try { unregister(); } catch (RuntimeException ignored) { }
    }

    public void close() {
        if (closed) return;
        closed = true;
        activity.getLifecycle().removeObserver(this);
        reset();
    }

    @Override public void onStateChanged(LifecycleOwner owner, Lifecycle.Event event) {
        if (closed) return;
        if ((event == Lifecycle.Event.ON_PAUSE && permission == null)
                || event == Lifecycle.Event.ON_STOP || event == Lifecycle.Event.ON_DESTROY) {
            reset();
            events.visibility(false);
            if (event == Lifecycle.Event.ON_DESTROY) close();
        } else if (event == Lifecycle.Event.ON_RESUME) {
            events.visibility(true);
        }
    }
}
