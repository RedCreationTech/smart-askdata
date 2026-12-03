// 独立 JDBC 读取达梦表的前四行，用于核验预览分页。
import java.nio.charset.StandardCharsets;
import java.sql.*;
import java.util.Base64;

class DamengSampleBaseline {
    static String encode(String value) {
        return value == null ? "N" : "V" + Base64.getEncoder().encodeToString(value.getBytes(StandardCharsets.UTF_8));
    }
    public static void main(String[] args) throws Exception {
        if (args.length != 2 || !args[0].matches("[A-Za-z_][A-Za-z0-9_]*")
                || !args[1].matches("[A-Za-z_][A-Za-z0-9_]*"))
            throw new IllegalArgumentException("只接受合法的表名和单列主键名");
        Class.forName("dm.jdbc.driver.DmDriver");
        String url = "jdbc:dm://" + System.getenv().getOrDefault("ZZ_DM_HOST", "127.0.0.1") + ":"
            + System.getenv().getOrDefault("ZZ_DM_PORT", "15236") + "?schema=SYSDBA";
        try (Connection conn = DriverManager.getConnection(url,
                System.getenv().getOrDefault("ZZ_DM_RO_USER", "askdata_ro"),
                System.getenv().getOrDefault("ZZ_DM_RO_PASSWORD", "askdata_ro"))) {
            conn.setReadOnly(true);
            String sql = "SELECT * FROM \"SYSDBA\".\"" + args[0]
                + "\" ORDER BY \"" + args[1] + "\" LIMIT 4";
            try (Statement stmt = conn.createStatement(); ResultSet rs = stmt.executeQuery(sql)) {
                ResultSetMetaData meta = rs.getMetaData();
                StringBuilder header = new StringBuilder("C");
                for (int i = 1; i <= meta.getColumnCount(); i++) header.append("\t").append(encode(meta.getColumnLabel(i)));
                System.out.println(header);
                while (rs.next()) {
                    StringBuilder row = new StringBuilder("R");
                    for (int i = 1; i <= meta.getColumnCount(); i++) row.append("\t").append(encode(rs.getString(i)));
                    System.out.println(row);
                }
            }
        }
    }
}
