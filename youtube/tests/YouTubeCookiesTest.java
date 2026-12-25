package app.daytube;

public class YouTubeCookiesTest {
    public static void main(String[] args) {
        String rows = "# Netscape HTTP Cookie File\r\n"
                + "#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t200\t__Secure-3PAPISID\ta=b\r\n"
                + "www.youtube.com\tFALSE\t/\tFALSE\t0\tPREF\tx\n"
                + ".youtube.com\tTRUE\t/\tTRUE\t100\tSTALE\tx\n"
                + ".youtube.com\tTRUE\t/account\tTRUE\t0\tPRIVATE\tx\n"
                + ".youtube.com\tTRUE\t/\tTRUE\t0\tBAD\tx; injected=y\n"
                + ".notyoutube.com\tTRUE\t/\tTRUE\t0\tOTHER\tx\n";
        String saved = YouTubeCookies.filter(rows, 100);
        assert YouTubeCookies.scoped(saved);
        assert saved.contains("#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t200\t__Secure-3PAPISID\ta=b\n");
        assert saved.contains("www.youtube.com\tFALSE\t/\tFALSE\t0\tPREF\tx\n");
        assert saved.contains(".youtube.com\tTRUE\t/account\tTRUE\t0\tPRIVATE\tx\n");
        assert !saved.contains("STALE") && !saved.contains("injected") && !saved.contains("notyoutube");
        assert YouTubeCookies.forResolver(saved, 199).equals(saved);
        assert YouTubeCookies.forResolver("200\tSAPISID=x\n0\tPREF=y\n", 200).equals("PREF=y");
        assert YouTubeCookies.header(saved, 199).equals("__Secure-3PAPISID=a=b; PREF=x");
        assert YouTubeCookies.status(saved, 199).equals("incomplete");
        String signedIn = YouTubeCookies.filter(rows + ".youtube.com\tTRUE\t/\tTRUE\t0\tLOGIN_INFO\tmock\n", 100);
        assert YouTubeCookies.status(signedIn, 199).equals("session");
        assert YouTubeCookies.status(signedIn, 200).equals("incomplete");
        String rotated = YouTubeCookies.merge(signedIn, signedIn,
                "#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t400\tLOGIN_INFO\tnew\n"
                + "www.youtube.com\tFALSE\t/\tFALSE\t0\tPREF\t\n"
                + ".google.com\tTRUE\t/\tTRUE\t0\tOTHER\tx\n", 100);
        assert YouTubeCookies.header(rotated, 100).equals("__Secure-3PAPISID=a=b; LOGIN_INFO=new");
        assert rotated.contains("#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t400\tLOGIN_INFO\tnew");
        assert !rotated.contains("OTHER");
        String late = YouTubeCookies.merge(signedIn, rotated,
                ".youtube.com\tTRUE\t/\tTRUE\t0\tLOGIN_INFO\tstale\n"
                + "www.youtube.com\tFALSE\t/\tFALSE\t0\tPREF\tstale\n"
                + "www.youtube.com\tFALSE\t/watch\tTRUE\t0\tWATCH\tok\n", 100);
        assert !late.contains("stale") && late.contains("WATCH") && late.contains("LOGIN_INFO\tnew");
        assert YouTubeCookies.merge(signedIn, null, rotated, 100) == null;
        assert YouTubeCookies.markers("PREF=LOGIN_INFO=x; SAPISID=mock").equals("incomplete");
        assert YouTubeCookies.markers(null).equals("none");
        assert YouTubeCookies.header(saved, 200).equals("PREF=x");
        assert YouTubeCookies.status(saved, 200).equals("guest");
        String guest = "\ufeff.youtube.com\ttrue\t/\tfalse\t300.25\tVISITOR_INFO1_LIVE\tx";
        String imported = YouTubeCookies.filter(guest, 200);
        assert YouTubeCookies.status(YouTubeCookies.merge(imported, imported,
                ".youtube.com\tTRUE\t/\tFALSE\t0\tVISITOR_INFO1_LIVE\t\n", 200), 200).equals("expired");
        assert YouTubeCookies.header(imported, 200).equals("VISITOR_INFO1_LIVE=x");
        assert YouTubeCookies.status(imported, 300).equals("expired");
        assert YouTubeCookies.forResolver(imported, 300).isEmpty();
        String nested = YouTubeCookies.filter(guest + "\nm.youtube.com\tFALSE\t/\tTRUE\t0\tSAPISID\tx\n"
                + ".youtube.com\tTRUE\t/watch\tTRUE\t0\tLOGIN_INFO\tx\n", 200);
        assert YouTubeCookies.status(nested, 200).equals("guest");
        for (String invalid : new String[]{"", "{}", guest, ".google.com\tTRUE\t/\tTRUE\t0\tSAPISID\tx",
                ".youtube.com\tTRUE\t/\tbad\t0\tSAPISID\tx"}) {
            try {
                YouTubeCookies.filter(invalid, 300);
                throw new AssertionError("Accepted an invalid or expired session");
            } catch (YouTubeCookies.ImportError expected) {
                assert !expected.getMessage().contains("SAPISID");
            }
        }
    }
}
