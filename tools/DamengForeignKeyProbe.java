// 只读探测达梦目录和 JDBC 元数据对声明外键的可见性。
import java.sql.*;

class DamengForeignKeyProbe {
    public static void main(String[] args) throws Exception {
        if (args.length != 1 || !args[0].matches("zz_fkc_[a-f0-9]{8}"))
            throw new IllegalArgumentException("需要验收子表名");
        Class.forName("dm.jdbc.driver.DmDriver");
        String url = "jdbc:dm://127.0.0.1:" + System.getenv().getOrDefault("ZZ_DM_PORT", "15236") + "?schema=SYSDBA";
        try (Connection c = DriverManager.getConnection(url, "askdata_ro", System.getenv().getOrDefault("ZZ_DM_RO_PASSWORD", "askdata_ro"))) {
            c.setReadOnly(true);
            try (ResultSet rs = c.getMetaData().getImportedKeys(null, "SYSDBA", args[0])) {
                while (rs.next()) System.out.println("JDBC_IMPORTED " + rs.getString("FKCOLUMN_NAME") + " "
                    + rs.getString("PKTABLE_SCHEM") + "." + rs.getString("PKTABLE_NAME") + "." + rs.getString("PKCOLUMN_NAME"));
            } catch (SQLException e) { System.out.println("JDBC_IMPORTED_ERROR " + e.getMessage().split("\\n")[0]); }
            String[] queries = {
                "SELECT COUNT(*) FROM ALL_CONS_COLUMNS WHERE TABLE_NAME = ?",
                "SELECT COUNT(*) FROM ALL_CONSTRAINTS WHERE TABLE_NAME = ? AND CONSTRAINT_TYPE='R'",
                "SELECT COUNT(*) FROM USER_CONS_COLUMNS WHERE TABLE_NAME = ?",
                "SELECT COUNT(*) FROM DBA_CONS_COLUMNS WHERE TABLE_NAME = ?",
                "SELECT COUNT(*) FROM ALL_IND_COLUMNS WHERE TABLE_NAME = ?",
                "SELECT COUNT(*) FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE WHERE TABLE_NAME = ?",
                "SELECT COUNT(*) FROM SYS.SYSCONS WHERE NAME = ?",
                "SELECT COUNT(*) FROM SYS.ALL_CONS_COLUMNS WHERE TABLE_NAME = ?"
            };
            for (String sql : queries) {
                try (PreparedStatement s = c.prepareStatement(sql)) {
                    s.setString(1, args[0]);
                    try (ResultSet rs = s.executeQuery()) { rs.next(); System.out.println(sql + " -> " + rs.getString(1)); }
                } catch (SQLException e) { System.out.println(sql + " -> ERROR " + e.getMessage().split("\\n")[0]); }
            }
        }
    }
}
