package org.example.kanamemory;

import java.nio.ShortBuffer;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executor;
import java.util.concurrent.TimeUnit;
import java.util.function.Consumer;
import java.util.function.Supplier;

/** One worker invocation per sealed clip. All service operations run on the UI executor. */
public final class JapaneseDecoder implements KanaSpeaking.OfflineDecoder {
    interface Probe {
        void check(Consumer<Boolean> installed);
        void destroy();
    }

    /**
     * Only an independently reviewed, local Japanese engine may implement this.
     * No microphone, network, storage, prompt or download. Return immediately.
     * Complete once with a final result, or null on refusal or disconnect.
     * destroy must cancel work and release any input view, even after a failed start.
     */
    public interface PcmSession {
        void submit(ShortBuffer input, int rate, Consumer<KanaSpeaking.Hypothesis> result);
        void destroy();
    }

    private final Executor main;
    private final Supplier<Probe> probes;
    private final Supplier<PcmSession> sessions;
    private final long probeMs;
    private final long recognitionMs;

    JapaneseDecoder(Executor main, Supplier<Probe> probes, Supplier<PcmSession> sessions,
                    long probeMs, long recognitionMs) {
        this.main = main;
        this.probes = probes;
        this.sessions = sessions;
        this.probeMs = probeMs;
        this.recognitionMs = recognitionMs;
    }

    static boolean japaneseInstalled(List<String> installed, List<String> online) {
        if (online == null || !online.isEmpty() || installed == null) return false;
        for (String tag : installed) {
            if ("ja".equalsIgnoreCase(tag) || "ja-JP".equalsIgnoreCase(tag)) return true;
        }
        return false;
    }

    boolean installed() throws InterruptedException {
        Probe probe = probes.get();
        return probe != null && Boolean.TRUE.equals(await(probe::check, probe::destroy, probeMs));
    }

    @Override public KanaSpeaking.Hypothesis decode(ShortBuffer samples, int rate)
            throws InterruptedException {
        if (sessions == null || rate != SpeakingClip.RATE || samples == null
                || !samples.isReadOnly() || !samples.hasRemaining()
                || samples.remaining() > rate * 15) return null;
        try {
            if (!installed() || Thread.currentThread().isInterrupted()) return null;
            PcmSession session = sessions.get();
            if (session == null) return null;
            ShortBuffer view = samples.slice().asReadOnlyBuffer();
            return await(done -> session.submit(view, rate, done), session::destroy, recognitionMs);
        } catch (RuntimeException ignored) {
            return null;
        }
    }

    // Late callbacks retain only this receipt, never the job, clip, or a consumed transcript.
    private static final class Receipt<T> implements Consumer<T> {
        final CountDownLatch done = new CountDownLatch(1);
        private T value;

        @Override public synchronized void accept(T result) {
            if (done.getCount() == 0) return;
            value = result;
            done.countDown();
        }

        synchronized T take() {
            done.countDown();
            T result = value;
            value = null;
            return result;
        }
    }

    private <T> T await(Consumer<Consumer<T>> start, Runnable destroy, long timeout)
            throws InterruptedException {
        Receipt<T> receipt = new Receipt<>();
        Thread worker = Thread.currentThread();
        try {
            if (worker.isInterrupted()) return null;
            main.execute(() -> {
                if (worker.isInterrupted() || receipt.done.getCount() == 0) return;
                try {
                    start.accept(receipt);
                } catch (RuntimeException ignored) {
                    receipt.accept(null);
                }
            });
            if (!receipt.done.await(timeout, TimeUnit.MILLISECONDS)) return null;
            return receipt.take();
        } finally {
            receipt.take();
            main.execute(() -> {
                try { destroy.run(); } catch (RuntimeException ignored) { }
            });
        }
    }
}
