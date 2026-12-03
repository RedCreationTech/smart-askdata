// Independent acceptance connection. Reads one SQL statement per line, returns only result rows.
import java.io.*;
import java.sql.*;
import java.util.*;

class ModelJdbcProbe {
    public static void main(String[] args) throws Exception {
        Class.forName(args[0]);
        try (Connection db = DriverManager.getConnection(args[1], args[2], System.getenv("FIELD_PROBE_SECRET"));
             BufferedReader input = new BufferedReader(new InputStreamReader(System.in, "UTF-8"))) {
            db.setAutoCommit(false);
            try (Statement st = db.createStatement()) {
                for (String sql; (sql = input.readLine()) != null;) {
                    if (!st.execute(sql)) continue;
                    try (ResultSet rs = st.getResultSet()) {
                        int width = rs.getMetaData().getColumnCount();
                        while (rs.next()) {
                            List<String> row = new ArrayList<>();
                            for (int i = 1; i <= width; i++) {
                                String value = rs.getString(i);
                                if (args.length == 4 && args[3].equals("encoded")) {
                                    row.add(value == null ? "N" : "V" + Base64.getEncoder().encodeToString(
                                            value.getBytes(java.nio.charset.StandardCharsets.UTF_8)));
                                } else {
                                    row.add(Objects.toString(value, "NULL"));
                                }
                            }
                            System.out.println(String.join("\t", row));
                        }
                    }
                }
            } finally {
                db.rollback();
            }
        }
    }
}
