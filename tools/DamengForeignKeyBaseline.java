// 使用独立 JDBC 查询达梦外键目录，账号与口令只从环境变量读取。
import java.sql.*;
import java.util.Base64;
import java.nio.charset.StandardCharsets;

class DamengForeignKeyBaseline {
    static String encode(String s) {
        return s == null ? "N" : "V" + Base64.getEncoder().encodeToString(s.getBytes(StandardCharsets.UTF_8));
    }
    public static void main(String[] args) throws Exception {
        if (args.length != 1 || !args[0].matches("zz_fkc_[a-f0-9]{8}"))
            throw new IllegalArgumentException("只接受本脚本创建的验收表名");
        Class.forName("dm.jdbc.driver.DmDriver");
        String url = "jdbc:dm://127.0.0.1:" + System.getenv().getOrDefault("ZZ_DM_PORT", "15236") + "?schema=SYSDBA";
        try (Connection conn = DriverManager.getConnection(url, System.getenv().getOrDefault("ZZ_DM_BASELINE_USER", "SYSDBA"),
                System.getenv().getOrDefault("ZZ_DM_BASELINE_PASSWORD", System.getenv().getOrDefault("ZZ_PASSWORD", "zztest1234")))) {
            conn.setReadOnly(true);
            try (ResultSet rs = conn.getMetaData().getImportedKeys(null, "SYSDBA", args[0])) {
                while (rs.next()) System.out.println("J\t" + encode(rs.getString("FKCOLUMN_NAME"))
                    + "\t" + encode(rs.getString("PKTABLE_SCHEM")) + "\t" + encode(rs.getString("PKTABLE_NAME"))
                    + "\t" + encode(rs.getString("PKCOLUMN_NAME")));
            }
            String fk = "SELECT cc.COLUMN_NAME,rk.OWNER,rk.TABLE_NAME,rcc.COLUMN_NAME FROM ALL_CONSTRAINTS k "
                + "JOIN ALL_CONS_COLUMNS cc ON cc.OWNER=k.OWNER AND cc.CONSTRAINT_NAME=k.CONSTRAINT_NAME "
                + "JOIN ALL_CONSTRAINTS rk ON rk.OWNER=k.R_OWNER AND rk.CONSTRAINT_NAME=k.R_CONSTRAINT_NAME "
                + "JOIN ALL_CONS_COLUMNS rcc ON rcc.OWNER=rk.OWNER AND rcc.CONSTRAINT_NAME=rk.CONSTRAINT_NAME "
                + "AND rcc.POSITION=cc.POSITION WHERE k.OWNER='SYSDBA' AND k.TABLE_NAME=? AND k.CONSTRAINT_TYPE='R'";
            try (PreparedStatement stmt = conn.prepareStatement(fk)) {
                stmt.setString(1, args[0]);
                try (ResultSet rs = stmt.executeQuery()) {
                    while (rs.next()) System.out.println("F\t" + encode(rs.getString(1)) + "\t" + encode(rs.getString(2))
                        + "\t" + encode(rs.getString(3)) + "\t" + encode(rs.getString(4)));
                }
            }
            try (PreparedStatement stmt = conn.prepareStatement("SELECT COMMENTS FROM ALL_TAB_COMMENTS WHERE OWNER='SYSDBA' AND TABLE_NAME=?")) {
                stmt.setString(1, args[0]);
                try (ResultSet rs = stmt.executeQuery()) { if (rs.next()) System.out.println("T\t" + encode(rs.getString(1))); }
            }
            try (PreparedStatement stmt = conn.prepareStatement("SELECT COLUMN_NAME,COMMENTS FROM ALL_COL_COMMENTS WHERE OWNER='SYSDBA' AND TABLE_NAME=?")) {
                stmt.setString(1, args[0]);
                try (ResultSet rs = stmt.executeQuery()) {
                    while (rs.next()) System.out.println("C\t" + encode(rs.getString(1)) + "\t" + encode(rs.getString(2)));
                }
            }
        }
    }
}
