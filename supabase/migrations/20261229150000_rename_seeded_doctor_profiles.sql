update public.profiles
set full_name = case full_name
    when 'Seed Doctor One' then 'Dr. Arjun'
    when 'Seed Doctor Two' then 'Dr. Nitesh'
end
where role = 'doctor'
  and full_name in ('Seed Doctor One', 'Seed Doctor Two');
