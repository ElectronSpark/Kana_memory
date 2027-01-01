package org.example.kanamemory;

import java.nio.ShortBuffer;
import java.util.Arrays;

/** One bounded private buffer. No filesystem or platform handles. */
final class SpeakingClip {
    static final int RATE = 16000;
    static final int CHUNK = RATE / 50;
    private final short[] pcm;
    private int count;
    private boolean sealed;
    private boolean nonzero;

    SpeakingClip(int seconds) {
        if (seconds < 1 || seconds > 15) throw new IllegalArgumentException();
        pcm = new short[seconds * RATE];
    }

    interface Reader {
        int read(short[] destination, int offset, int size);
    }

    int read(Reader reader) {
        if (sealed || full()) throw new IllegalStateException();
        int size = Math.min(CHUNK, pcm.length - count);
        int n = reader.read(pcm, count, size);
        if (n < 0 || n > size) throw new IllegalStateException();
        for (int i = count; i < count + n; i++) nonzero |= pcm[i] != 0;
        count += n;
        return n;
    }

    boolean full() { return count == pcm.length; }

    boolean seal() {
        sealed = true;
        return nonzero;
    }

    ShortBuffer input() {
        if (!sealed || !nonzero) throw new IllegalStateException();
        return ShortBuffer.wrap(pcm, 0, count).slice().asReadOnlyBuffer();
    }

    interface Player {
        int write(short[] source, int offset, int size);
    }

    void play(Player player) {
        if (!sealed || !nonzero || player.write(pcm, 0, count) != count)
            throw new IllegalStateException();
    }

    void erase() {
        Arrays.fill(pcm, (short) 0);
        count = 0;
        nonzero = false;
        sealed = true;
    }
}
