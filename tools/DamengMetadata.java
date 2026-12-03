// 独立 JDBC 数据库目录读取；口令只由环境变量传递。
import java.nio.charset.StandardCharsets;
import java.sql.*;
import java.util.Base64;

class DamengMetadata {
    static String encode(String s) {
        return Base64.getEncoder().encodeToString(s.getBytes(StandardCharsets.UTF_8));
    }
    public static void main(String[] args) throws Exception {
        Class.forName("dm.jdbc.driver.DmDriver");
        String host = System.getenv().getOrDefault("ZZ_DM_HOST", "127.0.0.1");
        String port = System.getenv().getOrDefault("ZZ_DM_PORT", "15236");
        String user = System.getenv().getOrDefault("ZZ_DM_RO_USER", "askdata_ro");
        String password = System.getenv().getOrDefault("ZZ_DM_RO_PASSWORD", "askdata_ro");
        String sql = "SELECT c.TABLE_NAME, c.COLUMN_NAME, c.DATA_TYPE, c.DATA_LENGTH, "
            + "c.DATA_PRECISION, c.DATA_SCALE, c.NULLABLE, "
            + "CASE WHEN EXISTS (SELECT 1 FROM ALL_CONSTRAINTS k JOIN ALL_IND_COLUMNS i "
            + "ON i.INDEX_OWNER=k.INDEX_OWNER AND i.INDEX_NAME=k.INDEX_NAME "
            + "AND i.TABLE_OWNER=k.OWNER AND i.TABLE_NAME=k.TABLE_NAME "
            + "WHERE k.OWNER=c.OWNER AND k.TABLE_NAME=c.TABLE_NAME "
            + "AND i.COLUMN_NAME=c.COLUMN_NAME AND k.CONSTRAINT_TYPE='P') THEN 1 ELSE 0 END "
            + "FROM ALL_TAB_COLUMNS c WHERE c.OWNER='SYSDBA' ORDER BY c.TABLE_NAME,c.COLUMN_ID";
        try (Connection conn = DriverManager.getConnection("jdbc:dm://" + host + ":" + port + "?schema=SYSDBA", user, password)) {
            conn.setReadOnly(true);
            try (Statement stmt = conn.createStatement(); ResultSet rs = stmt.executeQuery(sql)) {
                while (rs.next()) {
                    String type = rs.getString(3);
                    int length = rs.getInt(4);
                    int precision = rs.getInt(5);
                    boolean hasPrecision = !rs.wasNull();
                    int scale = rs.getInt(6);
                    if ((type.equals("VARCHAR") || type.equals("VARCHAR2") || type.equals("CHAR") || type.equals("NVARCHAR2")) && length > 0)
                        type += "(" + length + ")";
                    else if ((type.equals("DECIMAL") || type.equals("NUMERIC") || type.equals("NUMBER")) && hasPrecision)
                        type += "(" + precision + "," + scale + ")";
                    System.out.println(encode(rs.getString(1)) + "\t" + encode(rs.getString(2)) + "\t"
                        + encode(type) + "\t" + rs.getInt(8) + "\t" + ("Y".equals(rs.getString(7)) ? "1" : "0"));
                }
            }
        }
    }
}
