from supabase_client import supabase

try:
    response = (
        supabase
        .table("users")
        .select("id, full_name, email, role")
        .limit(5)
        .execute()
    )

    print("✅ Supabase connection successful!")
    print("Users found:")

    for user in response.data:
        print(user)

except Exception as e:
    print("❌ Supabase connection failed!")
    print(e)