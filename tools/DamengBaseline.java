// 独立于平台的只读 JDBC 验收基准；账号和口令只从环境变量读取。
import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;
import java.util.Base64;

class DamengBaseline {
    private static String env(String key, String fallback) {
        return System.getenv().getOrDefault(key, fallback);
    }

    private static String encode(String value) {
        if (value == null) throw new IllegalStateException("基准字段不能为 NULL");
        return Base64.getEncoder().encodeToString(value.getBytes(StandardCharsets.UTF_8));
    }

    public static void main(String[] args) throws Exception {
        Class.forName("dm.jdbc.driver.DmDriver");
        String url = "jdbc:dm://" + env("ZZ_DM_HOST", "127.0.0.1") + ":"
                     + env("ZZ_DM_PORT", "15236") + "?schema=SYSDBA";
        try (Connection conn = DriverManager.getConnection(url, env("ZZ_DM_RO_USER", "askdata_ro"),
                                                            env("ZZ_DM_RO_PASSWORD", "askdata_ro"))) {
            conn.setReadOnly(true);
            try (Statement stmt = conn.createStatement();
                 ResultSet rows = stmt.executeQuery("SELECT \"batch_no\", \"oos_no\" "
                     + "FROM \"SYSDBA\".\"oos_record\" ORDER BY \"batch_no\", \"oos_no\"")) {
                while (rows.next()) System.out.println(encode(rows.getString(1)) + "\t" + encode(rows.getString(2)));
            }
        }
    }
}
