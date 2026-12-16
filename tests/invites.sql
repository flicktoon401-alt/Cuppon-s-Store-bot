begin;
do $$
declare r jsonb; u bigint:=8801;
begin
 insert into users(tg_id,balance) values(u,500);
 insert into users(tg_id,invite_owner,invite_reward) values(8802,u,10);
 assert verify_invite(8802,u)=0;
 update users set captcha_ok=true where tg_id=8802;
 assert verify_invite(8802,8802)=0;
 assert verify_invite(8802,u)=10;
 assert verify_invite(8802,u)=0;
 assert (invite_stats(u)->>'earned')::numeric=10;
 assert (select balance=500 and bonus_credit=10 from users where tg_id=u);
 perform web_reserve_order(u,'CH1','ch1','x','X',1,100);
 r:=store_finish_order('CH1','completed',null,'["item"]',90,100);
 assert (r->'order'->>'bonus_used')::numeric=2;
 assert (r->>'balance')::numeric=402;
 r:=store_finish_order('CH1','completed',null,'["item"]',90,100);
 assert not (r->>'changed')::boolean;
 perform web_reserve_order(u,'WB2','wb2','x','X',1,100);
 r:=web_finish_order('WB2','completed',null,'["item"]',10,100);
 assert (r->'order'->>'charged')::numeric=95;
 perform web_reserve_order(u,'CH3','ch3','x','X',1,100);
 perform store_finish_order('CH3','failed');
 assert (select balance=307 and total_spent=193 and bonus_credit=3 from users where tg_id=u);
 assert use_invite_credit(u,100,100)=0;
 assert use_invite_credit(u,100,0)=0;
 assert use_invite_credit(u,100,110)=0;
 assert use_invite_credit(u,100,30)=3;
end $$;
rollback;

begin;
do $$
declare k text; r jsonb;
begin
 insert into users(tg_id,balance,bonus_credit) values(9001,20,4);
 k:=stock_manage('create',null,'{"name":"Demo","category":"Test","price":10,"cost":9,"max_qty":3,"low_at":1}','test')->>'key';
 perform stock_manage('import',k,'{"items":["item1","item2"]}','test');
 perform stock_manage('publish',k,'{}','test');
 r:=stock_buy(9001,k,1,10,'CH-own','own-invite',false);
 assert (r->'order'->>'bonus_used')::numeric=.2;
 assert (r->'order'->>'charged')::numeric=9.8;
 assert (select balance=10.2 and bonus_credit=3.8 from users where tg_id=9001);
end $$;
rollback;
