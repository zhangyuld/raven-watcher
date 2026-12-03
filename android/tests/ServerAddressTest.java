package com.ravenwatcher.mobile;

/** Pure JVM regression for user-entered origins and external-link isolation, without Android SDK. */
public final class ServerAddressTest {
    /** Cover local access, Quick Tunnel replacements, hostile prefix origins and invalid addresses. */
    public static void main(String[] args) {
        equal("https://demo.trycloudflare.com/", ServerAddress.normalize(" demo.trycloudflare.com "));
        equal("http://192.168.1.2:8765/", ServerAddress.normalize("http://192.168.1.2:8765"));
        equal("https://example.com/raven/", ServerAddress.normalize("https://EXAMPLE.com/raven"));
        equal("http://[::1]:8765/", ServerAddress.normalize("http://[::1]:8765"));
        truth(ServerAddress.sameOrigin("https://raven.example/", "https://raven.example:443/#/settings"));
        truth(!ServerAddress.sameOrigin("https://raven.example/", "https://raven.example.evil.test/"));
        truth(!ServerAddress.sameOrigin("https://raven.example/", "https://raven.example@evil.test/"));
        truth(!ServerAddress.sameOrigin("https://raven.example/", "http://raven.example/"));
        truth(!ServerAddress.sameOrigin("http://localhost:8765/", "http://localhost:8766/"));
        truth(!ServerAddress.sameOrigin("https://raven.example/", "intent://anything"));
        truth(!ServerAddress.sameOrigin("", "https://example.com/"));
        for (String value : new String[]{"", "file:///data/local", "javascript:alert(1)", "https://user:secret@example.com", "https://example.com?token=key", "https://example.com/#chat", "https://example.com:99999", "http://example.com:0", "https://example.com\\@evil.test", "host with spaces"}) {
            try { ServerAddress.normalize(value); throw new AssertionError("Accepted invalid URL"); }
            catch (IllegalArgumentException expected) {}
        }
        System.out.println("Server address tests passed: normalization, private hosts/IPv6, default ports, exact origins and rejected schemes/credentials.");
    }
    /** Fail with expected URL context only; tests contain no credentials from a real user. */
    private static void equal(String expected, String actual) { if (!expected.equals(actual)) throw new AssertionError(expected + " != " + actual); }
    /** Keep origin checks explicit and independent from assertions JVM flags. */
    private static void truth(boolean value) { if (!value) throw new AssertionError("Origin mismatch"); }
}
