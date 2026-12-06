package org.ebible.reader;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.FloatBuffer;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import ai.onnxruntime.OnnxTensor;
import ai.onnxruntime.OrtEnvironment;
import ai.onnxruntime.OrtException;
import ai.onnxruntime.OrtSession;

/**
 * Taiwanese and Hakka read aloud by the app itself.
 *
 * No phone has a voice for either, and the recordings the PC plays are far too
 * big to carry. The app carries instead the small voices taught from those
 * recordings (scripts/taiwanese_student.py, scripts/hakka_student.py): 16 MB
 * each, put in voice/<lang>/ by scripts/build_apk.py from what
 * scripts/build_voices.py makes for the website. The website runs them with
 * ONNX Runtime's web build, which a page opened from the APK's own files cannot
 * load; the app already has ONNX Runtime for search by meaning, so here the
 * page asks the app to run them instead.
 *
 * The page does all the knowing: it reads a verse's numbers from
 * voice/<lang>/<Book>.js, as on the website, and hands them over. This only
 * runs the model on each piece of the verse, puts the teacher's pause after
 * each, and gives back a WAV, which the page plays as it plays a recording. So
 * Listen, Stop and the run from verse to verse are the page's, the same on
 * every device.
 *
 * Nothing here touches Android, as with Meaning, so it can be run against the
 * same files on a desktop.
 */
final class OwnVoice {

    static final String DIR = "voice/";

    private final Meaning.Source src;
    private OrtEnvironment env;
    private OrtSession session;
    private String loaded;                             // the language whose voice the session is

    OwnVoice(Meaning.Source src) {
        this.src = src;
    }

    /** Whether this copy of the app carries a voice for that language. */
    boolean has(String lang) {
        try (InputStream in = src.open(DIR + lang + "/student.onnx")) {
            return in != null;
        } catch (IOException e) {
            return false;
        }
    }

    synchronized boolean loaded() {
        return session != null;
    }

    /**
     * A verse, read: a 16-bit mono WAV.
     *
     * @param ids    each piece's numbers, comma separated, the pieces split by
     *               ';' - without the blank the model reads between every two,
     *               which is put back here
     * @param pauses the silence after each piece, in seconds, comma separated
     * @param blank  the blank's number
     * @param scales the model's noise, length and noise-width scales
     * @param sr     its sample rate
     */
    synchronized byte[] wav(String lang, String ids, String pauses, int blank, float[] scales, int sr)
            throws IOException, OrtException {
        load(lang);
        String[] pieces = ids.split(";", -1);
        String[] gaps = pauses.split(",", -1);
        if (gaps.length != pieces.length) throw new IOException("a pause for every piece, and no more");
        List<float[]> parts = new ArrayList<>();
        int total = 0;
        for (int p = 0; p < pieces.length; p++) {
            String[] nums = pieces[p].split(",");
            long[][] x = new long[1][2 * nums.length + 1];
            java.util.Arrays.fill(x[0], blank);
            for (int i = 0; i < nums.length; i++) x[0][2 * i + 1] = Long.parseLong(nums[i].trim());
            float[] speech = run(x, scales);
            // the teacher's pause after every piece, the last one's too: it is
            // the gap before the next verse when a passage is heard together
            float[] gap = new float[Math.round(sr * Float.parseFloat(gaps[p].trim()))];
            parts.add(speech);
            parts.add(gap);
            total += speech.length + gap.length;
        }
        return wavOf(parts, total, sr);
    }

    private float[] run(long[][] x, float[] scales) throws OrtException {
        Map<String, OnnxTensor> in = new HashMap<>();
        try (OnnxTensor input = OnnxTensor.createTensor(env, x);
             OnnxTensor lengths = OnnxTensor.createTensor(env, new long[]{x[0].length});
             OnnxTensor sc = OnnxTensor.createTensor(env, scales)) {
            // an export without the scales input reads with the ones it was made with
            for (String name : session.getInputNames()) {
                if (name.equals("input")) in.put(name, input);
                else if (name.equals("input_lengths")) in.put(name, lengths);
                else if (name.equals("scales")) in.put(name, sc);
            }
            try (OrtSession.Result r = session.run(in)) {
                FloatBuffer b = ((OnnxTensor) r.get(0)).getFloatBuffer();
                float[] out = new float[b.remaining()];
                b.get(out);
                return out;
            }
        }
    }

    /**
     * One voice at a time is held. Loaded, a voice is about sixty megabytes of
     * floats (its weights are kept as 8-bit numbers in the file and widened as
     * it loads), and a reader who moves from Hakka to Taiwanese does not need
     * both in a phone's memory. The model is read whole from the APK and given
     * to ONNX Runtime as bytes, so, unlike the search model, no copy is left
     * in the app's storage to go stale with an update.
     */
    private void load(String lang) throws IOException, OrtException {
        if (session != null && lang.equals(loaded)) return;
        if (session != null) {
            session.close();
            session = null;
            loaded = null;
        }
        byte[] model = readAll(DIR + lang + "/student.onnx");
        env = OrtEnvironment.getEnvironment();
        OrtSession.SessionOptions opt = new OrtSession.SessionOptions();
        // Two threads, as for search: on the PC two read a verse at 28 times
        // the speed it is spoken, and a cheap phone's big core does a third
        // of that, still well ahead of the reader's ear.
        opt.setIntraOpNumThreads(2);
        session = env.createSession(model, opt);
        loaded = lang;
    }

    /** Brought up to 0.9 of full scale, as the PC's recordings are and the website's are. */
    private static byte[] wavOf(List<float[]> parts, int n, int sr) {
        float peak = 1e-9f;
        for (float[] p : parts) for (float s : p) peak = Math.max(peak, Math.abs(s));
        float g = 0.9f / peak;
        ByteBuffer b = ByteBuffer.allocate(44 + 2 * n).order(ByteOrder.LITTLE_ENDIAN);
        b.put("RIFF".getBytes()).putInt(36 + 2 * n).put("WAVE".getBytes()).put("fmt ".getBytes())
         .putInt(16).putShort((short) 1).putShort((short) 1).putInt(sr).putInt(sr * 2)
         .putShort((short) 2).putShort((short) 16).put("data".getBytes()).putInt(2 * n);
        for (float[] p : parts)
            for (float s : p) b.putShort((short) (Math.max(-1f, Math.min(1f, s * g)) * 32767));
        return b.array();
    }

    private byte[] readAll(String name) throws IOException {
        try (InputStream in = src.open(name)) {
            if (in == null) throw new IOException(name + " is not in this copy");
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[1 << 16];
            for (int r; (r = in.read(buf)) > 0; ) out.write(buf, 0, r);
            return out.toByteArray();
        }
    }
}
