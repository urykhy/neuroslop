package app.daybreak.weather;

import java.time.ZoneId;
import java.time.ZonedDateTime;

public class AlarmDisplayTest {
    private static void check(String time, String label, int minutes) {
        ZoneId zone = ZoneId.of("Europe/Moscow");
        long event = ZonedDateTime.parse("2026-12-27T" + time + ":00+03:00").toInstant().toEpochMilli();
        long result = AlarmDisplay.resolve(event, label, zone);
        if (result != event + minutes * 60000L) throw new AssertionError(time + " / " + label);
    }

    public static void main(String[] args) {
        check("06:40", "07:40", 60);
        check("17:15", "вс 17:30", 15);
        check("16:40", "16:40", 0);
        check("23:45", "12:15 AM", 30);
        check("17:15", "5:30 PM", 15);
        check("06:40", null, 0);
        check("06:40", "07:41", 0);
        check("06:40", "06:25", 0);
        check("06:40", "07:60", 0);
        check("06:40", "06:50 07:40", 0);
    }
}
