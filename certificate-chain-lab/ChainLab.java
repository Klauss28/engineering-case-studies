import java.io.FileInputStream;
import java.net.InetAddress;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyStore;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import java.util.ArrayList;
import java.util.List;
import javax.net.ssl.*;

/**
 * Starts a TLS server with each keystore from build-chain.sh and connects with a Java client.
 * Shows which certificates the server really sent, and whether the client accepted them.
 *
 * Run: java ChainLab.java
 */
public class ChainLab {
    static final char[] PASS = "changeit".toCharArray();
    static final Path OUT = Path.of("out");

    public static void main(String[] args) throws Exception {
        if (!Files.exists(OUT.resolve("leaf.crt"))) {
            System.err.println("Run build-chain.sh first.");
            System.exit(1);
        }
        String[] stores = {"1-leaf-only", "2-leaf-intermediate",
                           "3-leaf-intermediate-cross", "4-leaf-intermediate-selfsigned", 
                           "5-everything-selfsigned-first", "6-everything-cross-first"};
        // Expected results. The program exits 1 if reality differs.
        boolean[] oldOnly = {false, false, true, false, false, true};
        boolean[] both    = {false, true, true, true, true, true};

        boolean ok = true;
        ok &= round("Client trusts ONLY the old root (a typical older client)", stores, oldOnly, "old-root");
        ok &= round("Client trusts the old AND the new root (an updated client)", stores, both,
                    "old-root", "new-root-selfsigned");
        System.out.println(ok ? "All results as expected." : "UNEXPECTED RESULT, see above.");
        if (!ok) System.exit(1);
    }

    static boolean round(String title, String[] stores, boolean[] expected, String... roots) throws Exception {
        System.out.println(title);
        boolean ok = true;
        for (int i = 0; i < stores.length; i++) {
            Result r = connect(stores[i], roots);
            boolean match = r.accepted == expected[i];
            ok &= match;
            System.out.printf("  %-34s %-8s%s%n", stores[i], r.accepted ? "ACCEPTED" : "REJECTED", match ? "" : "  <-- unexpected");
            System.out.println("      server sent: " + r.sent);
            if (!r.accepted) System.out.println("      error: " + r.error);
        }
        System.out.println();
        return ok;
    }

    record Result(boolean accepted, String sent, String error) {}

    static Result connect(String store, String... roots) throws Exception {
        KeyStore ks = KeyStore.getInstance("PKCS12");
        try (var in = new FileInputStream(OUT.resolve(store + ".pfx").toFile())) { ks.load(in, PASS); }
        KeyManagerFactory kmf = KeyManagerFactory.getInstance("PKIX");
        kmf.init(ks, PASS);
        SSLContext serverCtx = SSLContext.getInstance("TLS");
        serverCtx.init(kmf.getKeyManagers(), null, null);

        KeyStore trust = KeyStore.getInstance("PKCS12");
        trust.load(null, null);
        CertificateFactory cf = CertificateFactory.getInstance("X.509");
        for (String root : roots) {
            try (var in = new FileInputStream(OUT.resolve(root + ".crt").toFile())) {
                trust.setCertificateEntry(root, cf.generateCertificate(in));
            }
        }
        TrustManagerFactory tmf = TrustManagerFactory.getInstance("PKIX");
        tmf.init(trust);
        RecordingTrustManager recorder = new RecordingTrustManager((X509ExtendedTrustManager) tmf.getTrustManagers()[0]);
        SSLContext clientCtx = SSLContext.getInstance("TLS");
        clientCtx.init(null, new TrustManager[]{recorder}, null);

        try (SSLServerSocket server = (SSLServerSocket) serverCtx.getServerSocketFactory()
                .createServerSocket(0, 5, InetAddress.getLoopbackAddress())) {
            Thread t = new Thread(() -> {
                try (SSLSocket s = (SSLSocket) server.accept()) {
                    s.startHandshake();
                    s.getInputStream().read();
                } catch (Exception expectedWhenClientRejects) { }
            });
            t.start();
            boolean accepted = false;
            String error = "";
            try (SSLSocket c = (SSLSocket) clientCtx.getSocketFactory().createSocket("localhost", server.getLocalPort())) {
                SSLParameters p = c.getSSLParameters();
                p.setEndpointIdentificationAlgorithm("HTTPS");   // check the host name too, like a real client
                c.setSSLParameters(p);
                c.setSoTimeout(5000);
                c.startHandshake();
                c.getOutputStream().write(1);
                accepted = true;
            } catch (SSLException e) {
                Throwable root = e;
                while (root.getCause() != null) root = root.getCause();
                error = root.getClass().getSimpleName() + ": " + root.getMessage();
            }
            t.join(5000);
            return new Result(accepted, recorder.describe(), error);
        }
    }

    /** Delegates to the normal trust manager, but remembers what the server sent. */
    static class RecordingTrustManager extends X509ExtendedTrustManager {
        final X509ExtendedTrustManager real;
        final List<String> sent = new ArrayList<>();
        RecordingTrustManager(X509ExtendedTrustManager real) { this.real = real; }

        String describe() { return String.join("  ->  ", sent); }
        void record(X509Certificate[] chain) {
            sent.clear();
            for (X509Certificate c : chain) sent.add(cn(c.getSubjectX500Principal().getName())
                    + " (by " + cn(c.getIssuerX500Principal().getName()) + ")");
        }
        static String cn(String dn) { return dn.replaceFirst("^CN=", "").replaceFirst(",O=.*$", ""); }

        public void checkServerTrusted(X509Certificate[] c, String a, java.net.Socket s) throws java.security.cert.CertificateException { record(c); real.checkServerTrusted(c, a, s); }
        public void checkServerTrusted(X509Certificate[] c, String a, SSLEngine e) throws java.security.cert.CertificateException { record(c); real.checkServerTrusted(c, a, e); }
        public void checkServerTrusted(X509Certificate[] c, String a) throws java.security.cert.CertificateException { record(c); real.checkServerTrusted(c, a); }
        public void checkClientTrusted(X509Certificate[] c, String a, java.net.Socket s) { throw new UnsupportedOperationException(); }
        public void checkClientTrusted(X509Certificate[] c, String a, SSLEngine e) { throw new UnsupportedOperationException(); }
        public void checkClientTrusted(X509Certificate[] c, String a) { throw new UnsupportedOperationException(); }
        public X509Certificate[] getAcceptedIssuers() { return real.getAcceptedIssuers(); }
    }
}
