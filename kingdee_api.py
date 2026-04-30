from flask import Flask, jsonify, request
import pymssql
import os
import ast
from datetime import datetime, date
import decimal

app = Flask(__name__)

DB_CONFIG = {
    'server': '172.16.10.107:1433',
    'user': 'sa',
    'password': 'Kdup392ncc',
    'database': 'kindgee',
    'charset': 'utf8',
    'autocommit': True
}

HOLIDAY_POLICY = {
    'annual': 'jDdhhb4aQj66IQpXprq5M1/BCRA=',
    'comp': 'jk1MWCKzSnqsLeiF+RU4nV/BCRA='
}


def decode_unicode_escape(s):
    '解码 Unicode 转义字符串'
    if isinstance(s, str) and '\\u' in s:
        try:
            return ast.literal_eval(f'"{s}"')
        except:
            try:
                return s.encode('latin1').decode('unicode_escape')
            except:
                pass
    return s


def get_db_connection():
    return pymssql.connect(**DB_CONFIG)


def serialize_row(row):
    '序列化处理，修复中文乱码'
    result = {}
    for key, value in row.items():
        if isinstance(value, (date, datetime)):
            result[key] = value.strftime('%Y-%m-%d')
        elif isinstance(value, decimal.Decimal):
            result[key] = float(value)
        elif isinstance(value, str):
            result[key] = decode_unicode_escape(value)
        elif isinstance(value, bytes):
            try:
                result[key] = value.decode('utf-8')
            except:
                result[key] = value.decode('utf-8', errors='ignore')
        else:
            result[key] = value
    return result


@app.route('/api/hrla', methods=['GET'])
def get_hrla_data():
    conn = None
    try:
        check_years = request.args.get('years', 2, type=int)
        dept_filter = request.args.get('dept', '')
        
        current_year = datetime.now().year
        year_list = list(range(current_year - check_years + 1, current_year + 1))
        year_params = ','.join([str(y) for y in year_list])
        
        conn = get_db_connection()
        cursor = conn.cursor(as_dict=True)
        
        sql = f"""
        WITH 
        annual_leave AS (
            SELECT 
                FProposerID,
                FYear,
                FUsedLimit,
                FRemainLimit,
                FRealLimit
            FROM T_HR_ATS_HolidayLimit
            WHERE FHolidayPolicyID = %s
              AND FYear IN ({year_params})
        ),
        comp_leave AS (
            SELECT 
                FProposerID,
                FYear,
                FUsedLimit,
                FRemainLimit,
                FRealLimit
            FROM T_HR_ATS_HolidayLimit
            WHERE FHolidayPolicyID = %s
              AND FYear IN ({year_params})
        ),
        employee_usage AS (
            SELECT 
                p.FID,
                p.FNumber AS emp_no,
                p.FName_l2 AS name,
                dep.FName_l2 AS dept,
                pos.FName_l2 AS position,
                p.FHireDate AS hire_date,
                
                ISNULL(SUM(a.FRealLimit), 0) AS annual_limit_total,
                ISNULL(SUM(a.FRemainLimit), 0) AS annual_remain_total,
                
                ISNULL(SUM(c.FRealLimit), 0) AS comp_limit_total,
                ISNULL(SUM(c.FRemainLimit), 0) AS comp_remain_total,
                
                {check_years} AS no_leave_years
                
            FROM T_BD_Person p
            LEFT JOIN T_HR_PersonPosition pp ON p.FID = pp.FPersonID
            LEFT JOIN T_ORG_Position pos ON pp.FPrimaryPositionID = pos.FID
            LEFT JOIN T_ORG_BaseUnit dep ON pp.FPersonDep = dep.FID
            LEFT JOIN annual_leave a ON p.FID = a.FProposerID
            LEFT JOIN comp_leave c ON p.FID = c.FProposerID
            
            WHERE (%s = '' OR dep.FName_l2 LIKE %s)
            
            GROUP BY p.FID, p.FNumber, p.FName_l2, dep.FName_l2, pos.FName_l2, p.FHireDate
            
            HAVING 
                ISNULL(SUM(a.FUsedLimit), 0) = 0
                AND ISNULL(SUM(c.FUsedLimit), 0) = 0
                AND ISNULL(SUM(a.FRealLimit), 0) > 0
                AND ISNULL(SUM(c.FRealLimit), 0) > 0
        )
        SELECT 
            emp_no,
            name,
            dept,
            position,
            hire_date,
            
            annual_limit_total AS annual_limit,
            annual_remain_total AS annual_remain,
            
            comp_limit_total AS comp_limit,
            comp_remain_total AS comp_remain,
            
            no_leave_years,
            
            CASE 
                WHEN no_leave_years >= 3 THEN 'Severe'
                WHEN no_leave_years >= 2 THEN 'High'
                ELSE 'Normal'
            END AS risk_level_code
            
        FROM employee_usage
        
        ORDER BY 
            CASE 
                WHEN no_leave_years >= 3 THEN 1
                WHEN no_leave_years >= 2 THEN 2
                ELSE 3
            END,
            emp_no
        """
        
        cursor.execute(sql, (
            HOLIDAY_POLICY['annual'],
            HOLIDAY_POLICY['comp'],
            dept_filter,
            f'%{dept_filter}%'
        ))
        
        result = cursor.fetchall()
        
        # 风险等级映射
        risk_map = {
            'Severe': 'HRLA-严重',
            'High': 'HRLA-高危',
            'Normal': 'HRLA-关注'
        }
        
        data = []
        for row in result:
            item = serialize_row(dict(row))
            # 映射风险等级
            item['risk_level'] = risk_map.get(item.pop('risk_level_code', ''), 'HRLA-关注')
            item['risk_type'] = '年假+调休均未休'
            data.append(item)
        
        return jsonify({
            "code": 0,
            "msg": "success",
            "data": {
                "check_years": check_years,
                "year_range": year_list,
                "current_year": current_year,
                "count": len(data),
                "hrla_list": data,
                "generated_at": datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            }
        })
        
    except Exception as e:
        import traceback
        return jsonify({
            "code": -1,
            "msg": str(e),
            "detail": traceback.format_exc(),
            "data": None
        }), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/leave/detail/<emp_no>', methods=['GET'])
def get_employee_leave_detail(emp_no):
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(as_dict=True)
        
        sql = """
        SELECT 
            p.FNumber AS emp_no,
            p.FName_l2 AS name,
            CASE 
                WHEN b.FHolidayPolicyID = 'jDdhhb4aQj66IQpXprq5M1/BCRA=' THEN 'Annual'
                WHEN b.FHolidayPolicyID = 'jk1MWCKzSnqsLeiF+RU4nV/BCRA=' THEN 'Comp'
                ELSE 'Other'
            END AS leave_type_code,
            b.FYear,
            b.FStandardLimit AS standard_limit,
            b.FAddOrSubLimit AS adjust_limit,
            b.FRealLimit AS real_limit,
            b.FUsedLimit AS used_limit,
            b.FRemainLimit AS remain_limit,
            b.FCycleBeginDate AS cycle_begin,
            b.FCycleEndDate AS cycle_end,
            b.FDelayDate AS delay_date
        FROM T_BD_Person p
        JOIN T_HR_ATS_HolidayLimit b ON p.FID = b.FProposerID
        WHERE p.FNumber = %s
          AND b.FYear >= YEAR(GETDATE()) - 2
        ORDER BY b.FYear DESC, leave_type_code
        """
        
        cursor.execute(sql, (emp_no,))
        result = cursor.fetchall()
        
        # 假期类型映射
        type_map = {
            'Annual': '年假',
            'Comp': '调休假',
            'Other': '其他'
        }
        
        data = []
        for row in result:
            item = serialize_row(dict(row))
            item['leave_type'] = type_map.get(item.pop('leave_type_code', ''), '其他')
            data.append(item)
        
        return jsonify({
            "code": 0,
            "data": data
        })
        
    except Exception as e:
        return jsonify({"code": -1, "msg": str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/health', methods=['GET'])
def health_check():
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT 1")
        conn.close()
        return jsonify({
            "status": "ok",
            "db": "connected",
            "time": datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        })
    except Exception as e:
        return jsonify({
            "status": "error",
            "db": str(e)
        }), 500


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port)
    print("=" * 60)
    print("金蝶 s-HR HRLA 预警 API")
    print("=" * 60)
    print(f"数据库: 172.16.10.107:1433 / kindgee")
    print(f"健康检查: http://localhost:5000/api/health")
    print(f"HRLA查询: http://localhost:5000/api/hrla?years=2")
    print(f"员工明细: http://localhost:5000/api/leave/detail/<工号>")
    print("=" * 60)