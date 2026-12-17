package org.example.kanamemory;

import android.app.Application;
import android.system.Os;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.concurrent.FutureTask;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;
import org.json.JSONObject;

/** Keep large read-only databases independent of the Python code archive. */
public final class KanaApplication extends Application {
    private static final String TEACHING = "teaching_content.sqlite3";
    private static final String ANNOTATIONS = "sentence_annotations.sqlite3";
    private static final String PREFIX = "assets/kanamemory/";
    private static volatile FutureTask<String> teaching;
    private static volatile FutureTask<String> annotations;

    @Override public void onCreate() {
        super.onCreate();
        teaching = prepare(TEACHING);
        annotations = prepare(ANNOTATIONS);
    }

    private FutureTask<String> prepare(String name) {
        FutureTask<String> task = new FutureTask<>(() -> materialize(name));
        new Thread(task, "KanaMemory-" + name).start();
        return task;
    }

    public static String bundledDatabase(String name) throws Exception {
        if (TEACHING.equals(name)) return teaching.get();
        if (ANNOTATIONS.equals(name)) return annotations.get();
        throw new IllegalArgumentException("Unknown database");
    }

    private String materialize(String name) throws Exception {
        try (ZipFile apk = new ZipFile(getPackageCodePath())) {
            ZipEntry entry = apk.getEntry(PREFIX + name);
            ZipEntry manifest = apk.getEntry(PREFIX + "index.json");
            if (entry == null && ANNOTATIONS.equals(name)) return null;
            if (entry == null || manifest == null || manifest.getSize() > 1024)
                throw new IllegalStateException("Missing bundled database");
            byte[] raw = new byte[(int) manifest.getSize()];
            try (java.io.DataInputStream input = new java.io.DataInputStream(apk.getInputStream(manifest))) {
                input.readFully(raw);
            }
            String expected = new JSONObject(new String(raw, StandardCharsets.UTF_8)).getString(name);
            if (!expected.matches("[0-9a-f]{64}")) throw new IllegalStateException("Invalid database identity");
            File dir = new File(getNoBackupFilesDir(), "course-assets");
            if (!dir.mkdirs() && !dir.isDirectory()) throw new java.io.IOException("Cannot create database directory");
            File target = new File(dir, name);
            File stamp = new File(dir, name + ".sha256");
            if (target.isFile() && target.length() == entry.getSize() && stamp.length() == 64) {
                byte[] digest = new byte[64];
                try (java.io.DataInputStream input = new java.io.DataInputStream(new FileInputStream(stamp))) {
                    input.readFully(digest);
                }
                if (expected.equals(new String(digest, StandardCharsets.US_ASCII))) return target.getPath();
            }
            File staging = new File(dir, name + ".part");
            try {
                MessageDigest hash = MessageDigest.getInstance("SHA-256");
                long bytes = 0;
                try (InputStream input = getAssets().open("kanamemory/" + name,
                        android.content.res.AssetManager.ACCESS_STREAMING);
                     FileOutputStream out = new FileOutputStream(staging)) {
                    byte[] buffer = new byte[256 * 1024];
                    int n;
                    while ((n = input.read(buffer)) != -1) {
                        hash.update(buffer, 0, n);
                        out.write(buffer, 0, n);
                        bytes += n;
                    }
                    out.getFD().sync();
                }
                String digest = String.format(java.util.Locale.ROOT, "%064x", new java.math.BigInteger(1, hash.digest()));
                if (bytes != entry.getSize() || !expected.equals(digest))
                    throw new java.io.IOException("Bundled database did not verify");
                if (stamp.exists() && !stamp.delete()) throw new java.io.IOException("Cannot invalidate old identity");
                Os.rename(staging.getPath(), target.getPath());
                try (FileOutputStream out = new FileOutputStream(stamp)) {
                    out.write(expected.getBytes(StandardCharsets.US_ASCII));
                }
                return target.getPath();
            } finally {
                if (staging.exists()) staging.delete();
            }
        }
    }
}
