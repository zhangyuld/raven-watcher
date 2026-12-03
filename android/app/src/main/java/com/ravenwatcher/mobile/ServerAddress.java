package com.ravenwatcher.mobile;

import java.net.URI;
import java.net.URISyntaxException;
import java.util.Locale;

/** Validate the user-selected service and keep webpage navigation inside its origin. */
public final class ServerAddress {
    private ServerAddress() {}

    /** Accept HTTPS by default and explicit HTTP for local network access; reject credentials and ambiguous URLs. */
    public static String normalize(String input) {
        String value = input == null ? "" : input.trim();
        if (value.isEmpty() || value.length() > 2048 || value.matches(".*[\\s\\\\].*"))
            throw new IllegalArgumentException("请输入有效的服务地址");
        if (!value.contains("://")) value = "https://" + value;
        try {
            URI uri = new URI(value);
            String scheme = uri.getScheme().toLowerCase(Locale.ROOT);
            if ((!scheme.equals("https") && !scheme.equals("http")) || uri.getHost() == null
                    || uri.getRawUserInfo() != null || uri.getRawQuery() != null || uri.getRawFragment() != null
                    || uri.getPort() == 0 || uri.getPort() > 65535)
                throw new IllegalArgumentException("地址需为 http:// 或 https://，不能包含账号、查询参数或锚点");
            String normalized = new URI(scheme, null, uri.getHost().toLowerCase(Locale.ROOT), uri.getPort(),
                    uri.getPath().isEmpty() ? "/" : uri.getPath(), null, null).normalize().toASCIIString();
            return normalized.endsWith("/") ? normalized : normalized + "/";
        } catch (URISyntaxException error) {
            throw new IllegalArgumentException("服务地址格式不正确");
        }
    }

    /** Compare scheme, host and effective port rather than vulnerable string prefixes. */
    public static boolean sameOrigin(String service, String candidate) {
        try {
            URI a = URI.create(service), b = URI.create(candidate);
            return a.getHost() != null && b.getHost() != null && a.getScheme().equalsIgnoreCase(b.getScheme())
                    && a.getHost().equalsIgnoreCase(b.getHost()) && port(a) == port(b) && b.getRawUserInfo() == null;
        } catch (IllegalArgumentException error) { return false; }
    }

    /** Match browser default ports when a URL omits the explicit number. */
    private static int port(URI uri) { return uri.getPort() >= 0 ? uri.getPort() : "https".equalsIgnoreCase(uri.getScheme()) ? 443 : 80; }
}
